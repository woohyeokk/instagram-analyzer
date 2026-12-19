"""아이디가 바뀐 같은 사람을 하나로 묶는다. 규칙은 docs/ranking-design.md의 2번을 따른다.

근거는 사용자가 확정한 쌍(username_links)과 댓글 작성자의 IGSID(commenter_usernames)뿐이다.
DB의 accounts는 합치지 않고, 집계할 때만 이 묶음을 쓴다.
"""

import sqlite3
from collections import defaultdict

from instagram_analyzer.kst import kst_date

Node = tuple[str, str]  # ("name", 소문자 아이디) 또는 ("igsid", IGSID)
Person = Node  # 묶음을 대표하는 Node

# 아이디를 본 때. 큰 것이 최근이다: (날짜, 종류, 번호, 번호, 번호)
_Seen = tuple[str, int, int, int, int]
_LINK, _ZIP, _API = range(3)


class People:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._parent: dict[Node, Node] = {}
        self._holder: dict[str, str] = {}  # 아이디 → 그 아이디를 가장 최근에 쓴 IGSID
        seen: list[tuple[Node, str, _Seen]] = []
        self._read_commenters(conn, seen)
        self._read_links(conn, seen)

        self._names: dict[Person, dict[str, _Seen]] = defaultdict(dict)
        for node, name, when in seen:
            names = self._names[self._find(node)]
            names[name] = max(when, names.get(name, when))

    def _read_commenters(self, conn: sqlite3.Connection, seen: list) -> None:
        rows = conn.execute(
            """
            SELECT from_id, lower(username), fetched_at, last_sync_id, first_sync_id, c.rowid
            FROM commenter_usernames c JOIN api_syncs s ON s.id = last_sync_id
            ORDER BY last_sync_id, first_sync_id, c.rowid
            """
        )
        for from_id, name, fetched_at, *order in rows:
            # 같은 아이디를 다른 사람이 이어 썼으면 마지막 IGSID가 남는다.
            self._holder[name] = from_id
            seen.append((("igsid", from_id), name, (str(kst_date(fetched_at)), _API, *order)))

    def _read_links(self, conn: sqlite3.Connection, seen: list) -> None:
        links = conn.execute(
            """
            SELECT link.id, lower(old.username), lower(new.username) FROM username_links link
            JOIN accounts old ON old.id = old_account_id
            JOIN accounts new ON new.id = new_account_id
            WHERE status = 'confirmed'
            """
        ).fetchall()
        for link_id, old, new in links:
            first, second = self._node(old), self._node(new)
            self._parent[self._find(first)] = self._find(second)
            seen.append((first, old, ("", _LINK, 0, link_id, 0)))
            seen.append((second, new, ("", _LINK, 1, link_id, 0)))
        for name, day, import_id in conn.execute(
            """
            SELECT DISTINCT lower(username), snapshot_date, import_id FROM relation_items
            JOIN accounts ON accounts.id = account_id
            JOIN imports ON imports.id = import_id
            WHERE section IN ('followers', 'following') AND (
                account_id IN (SELECT old_account_id FROM username_links
                               UNION SELECT new_account_id FROM username_links)
                OR lower(username) IN (SELECT lower(username) FROM commenter_usernames)
            )
            """
        ):
            seen.append((self._node(name), name, (day, _ZIP, import_id, 0, 0)))

    def _find(self, node: Node) -> Node:
        while (parent := self._parent.get(node, node)) != node:
            node = parent
        return node

    def _node(self, username: str) -> Node:
        name = username.lower()
        return ("igsid", self._holder[name]) if name in self._holder else ("name", name)

    def by_name(self, username: str) -> Person:
        return self._find(self._node(username))

    def by_igsid(self, from_id: str) -> Person:
        return self._find(("igsid", from_id))

    def usernames(self, person: Person) -> list[str]:
        """이 사람의 아이디. 최근에 본 것부터다. 아이디를 모르는 IGSID면 빈 목록."""
        if names := self._names.get(person):
            return sorted(names, key=lambda name: (names[name], name), reverse=True)
        kind, value = person
        return [value] if kind == "name" else []
