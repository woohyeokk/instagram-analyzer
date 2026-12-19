# instagram-analyzer
내 인스타그램 팔로우·교류 분석 프로그램

## 실행 (Windows)

처음 한 번만 준비한다.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

그다음부터는 `run_app.bat`을 더블클릭한다. 브라우저가 자동으로 열린다. 직접 실행하려면:

```powershell
.venv\Scripts\python.exe -m streamlit run app.py
```

인스타그램에서 받은 "내 정보 다운로드" ZIP(JSON 형식)을 「가져오기」 화면에 끌어다 놓으면 「관계」 화면에서 결과를 볼 수 있다. 데이터는 이 PC의 `data/` 폴더에만 저장된다.

내 게시물과 팔로워 수, 게시물의 댓글, 나를 태그한 게시물은 「설정」 화면에서 Instagram Graph API 토큰을 저장한 뒤 「가져오기」 화면의 "Graph API 새로 받기"로 받는다. 토큰은 `data/secrets/`에만 저장된다.

게시물의 좋아요 누른 사람은 API로 받을 수 없어 직접 붙여넣는다. PC 브라우저에서 내 게시물의 좋아요 목록을 드래그해 복사한 뒤 「좋아요 붙여넣기」 화면의 칸을 누르고 Ctrl+V 하면, 뽑은 아이디를 확인하고 저장할 수 있다.

### 계정 전환

내 계정이 둘 이상이면 사이드바 맨 위의 계정 이름을 눌러 바꾼다. "계정 추가"를 누르면 빈 계정이 만들어지고 가져오기 화면이 열린다. 거기서 그 계정의 ZIP을 처음 가져오면 파일 이름의 아이디가 계정 이름이 된다.

- 첫 계정의 데이터는 `data/`에, 추가한 계정은 `data/accounts/account-2/`처럼 폴더를 나눠 저장하므로 기록이 섞이지 않는다.
- 다른 계정의 ZIP을 넣으면 저장하지 않고 알려준다. 파일 이름을 바꿔 아이디를 읽을 수 없으면 경고만 나온다.
- 비공개 계정처럼 Graph API를 쓸 수 없으면 ZIP만 가져오면 된다. 토큰이 없는 계정에는 Graph API와 좋아요 붙여넣기 메뉴가 보이지 않는다(토큰은 「설정」에서 저장).
- 계정은 브라우저 탭마다 따로 고를 수 있고, 새 탭은 마지막으로 고른 계정으로 열린다.

`import_export.py`는 ZIP이 `data/accounts/<계정>/` 안에 있으면 그 계정에, 아니면 첫 계정에 저장한다.

### 원본 확인

받은 원본에 어떤 필드가 있는지는 아래 명령으로 확인한다. 필드 이름과 개수만 나오고 값은 나오지 않는다.

```powershell
.venv\Scripts\python.exe show_raw_fields.py
```

좋아요 붙여넣기 원본(`data/raw/<날짜>/likes-….html` 또는 `.txt`)의 경로를 뒤에 적으면 링크와 줄 개수를 보여준다.
