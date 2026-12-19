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

받은 원본에 어떤 필드가 있는지는 아래 명령으로 확인한다. 필드 이름과 개수만 나오고 값은 나오지 않는다.

```powershell
.venv\Scripts\python.exe show_raw_fields.py
```

좋아요 붙여넣기 원본(`data/raw/<날짜>/likes-….html` 또는 `.txt`)의 경로를 뒤에 적으면 링크와 줄 개수를 보여준다.
