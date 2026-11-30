# pikopark-mcp

PICO PARK(Steam, 무료판 app 1509960)를 LLM 에이전트가 플레이하게 하는 실험.

- 최종 목표: 에이전트들끼리 협동 플레이하는 **영상** 만들기
- 1차 목표: **에이전트 하나가 8마리를 모두 조종해 모든 스테이지 클리어**
- 진행 상황(2026-11-28): WORLD 1의 1-1, 1-2, 1-3 클리어. 1-4 진행 중

## 구조

```
native/proxy/   게임 폴더에 넣는 dinput8.dll 프록시 (C++, VS2022)
pikopark/       에이전트 쪽 Python 패키지 (MCP 서버)
agent/          플레이 에이전트 실행 하네스와 시스템 프롬프트
tools/          개발·조사용 스크립트
re/scripts/     Ghidra 헤드리스 스크립트
docs/notes.md   메모리 구조와 조사 기록
```

### dinput8.dll 프록시 (`native/proxy`)

게임이 시작할 때 자기 폴더의 `dinput8.dll`을 읽는 점을 이용한다. 다른 프로세스에 코드를 주입하지 않는다.

- **프레임 게이트**: 메시지 루프(`PeekMessageA`)에서 게임을 세우고, N프레임만 진행시킨다. 멈춘 동안 게임 시계(`QueryPerformanceCounter`)는 흐르지 않고, 진행 모드에서는 화면 한 장마다 정확히 1/60초씩 간다. 그래서 프레임 단위로 결정적이다.
- **녹화와 스크린샷**: 스왑체인 `Present`에서 백버퍼를 읽어 ffmpeg로 인코딩한다. 진행된 프레임만 기록되므로 멈춘 시간은 영상에 남지 않는다.
- **가짜 Steam Input**: `SteamInput001` 인터페이스를 가짜로 바꿔 컨트롤러 N개(최대 16)를 흉내 낸다. 8인 로컬 플레이가 실기기 없이 된다.
- **키보드 주입**: DirectInput 키보드 상태에 키를 섞는다(창이 뒤에 있어도 됨).
- **상태 읽기**: RTTI로 클래스를 판별하고, 전역 `SeqManager`에서 현재 스테이지의 액터 목록을 따라가 JSON으로 돌려준다.
- **제어 통로**: `\\.\pipe\pikoagent`, 한 줄 명령 / 한 줄 응답. 여러 클라이언트 동시 접속 가능(관찰자는 읽기 명령만 쓸 것).

주요 명령: `pause`, `run`, `step N`, `padbits m0 m1 ...`, `pads N`, `actors`, `shot path.bmp`, `rec fps ffmpeg | out.mp4`, `recstop`, `keys dik...`, 조사용 `vtables`, `census`, `read`, `findptr`, `write`.

### MCP 서버 (`pikopark`)

| 도구 | 하는 일 |
|---|---|
| `state` | 화면에 보이는 것을 글로: 지형(벽, 바닥, 구멍, 높이), 플레이어 상태, 화면 안 물체(그려진 범위와 상태) |
| `run_ticks` | 매 프레임 8명의 버튼을 정하는 Lua `tick(t)` 실행. 실행 중에만 게임이 흐른다 |
| `look` | 스크린샷 |
| `retry` | 일시정지 메뉴 → RETRY |
| `next_stage` | 클리어 후 다음 스테이지 시작 |

정보 원칙(`pikopark/screen.py`): **화면에 보이는 것만, 보이는 그대로** 전한다.

- 지형과 물체는 카메라 시야 안만 준다. 시야 밖 지형 조회는 `nil`.
- 물체는 생김새로 부른다(door, key, switch, box, platform, wall, bridge). 그려진 숫자는 화면에 그려진 값 그대로, 숫자로만 준다("6"이 그려진 표지판). 고양이에게 가려지면 가려졌다고 한다. 뜻은 에이전트가 알아낸다.
- 화면 끝에 걸친 지형과 물체는 화면 안 부분만 주고 "화면 밖으로 이어짐"을 붙인다. 접혀서 바닥 속에 있는 다리처럼 그려지지 않는 것은 주지 않는다.
- 스테이지 고유 장치는 `pikopark/stagefx/<스테이지>.py`에 같은 원칙으로 묘사한다.

스테이지 지형과 배치는 게임에 들어 있는 Lua 스테이지 스크립트를 실제로 실행해서 얻는다(`pikopark/stages.py`).

## 설치와 실행

필요한 것: Windows, Steam판 PICO PARK, Visual Studio 2022(C++, Build Tools도 됨), Python 3.12, (조사용) Ghidra 12 + JDK 25

경로는 PC마다 다르므로 고정하지 않는다. 명령은 저장소 루트에서 실행한다.

| 무엇 | 찾는 방법 |
|---|---|
| 게임 폴더 | `PIKOPARK_GAME_DIR` 환경 변수, 없으면 Steam `libraryfolders.vdf`의 라이브러리 중 `appmanifest_1509960.acf`가 있는 곳 (`tools\gamedir.ps1`) |
| 작업 폴더 | 스크립트 위치 기준 상대 경로 |
| vcvars64.bat | `VCVARS64` 환경 변수, 없으면 vswhere로 찾음 |
| Ghidra | `GHIDRA_INSTALL_DIR` 환경 변수, 없으면 `C:\Tools\ghidra_*` 중 최신 |
| Claude Code | `~\.local\bin\claude.exe`, 없으면 PATH의 `claude` |

```powershell
# 1. 프록시 빌드
native\proxy\build.bat

# 2. Python 환경
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. ffmpeg: bin\ffmpeg.exe 에 둔다 (녹화용)

# 4. 게임에서 스테이지 스크립트 추출 (re/lua 생성; 게임 업데이트 후에도 다시)
New-Item -ItemType Directory -Force re\bin | Out-Null
Copy-Item (Join-Path (tools\gamedir.ps1) pico_park.exe) re\bin\
.\.venv\Scripts\python.exe tools\extract_lua.py

# 5. 게임 폴더에 pikoagent.ini ([hooks] pads=8) 를 두고, DLL 복사 후 실행
tools\restart_game.ps1

# 6. 8인 게임으로 원하는 스테이지까지 (월드, 스테이지)
python tools\goto_stage.py 8 1 1

# 7. 에이전트 전용 Claude Code 설정 폴더에 로그인 (PC마다 한 번, 브라우저 승인 후 코드 붙여넣기)
powershell -NoExit -File tools\agent_login.ps1

# 8. 에이전트 실행
.\.venv\Scripts\python.exe agent\run_agent.py "1-1을 클리어해줘" --model opus
```

## 주의

- **게임을 Steam 경유로 띄우지 말 것.** Steam 오버레이가 같은 `Present`를 후킹해 서로 재귀 호출하다 게임이 꺼진다. `tools/restart_game.ps1`은 exe를 직접 실행한다(`SteamAppId` 환경 변수).
- 메모리 오프셋은 빌드 26070852 기준이다. 게임이 업데이트되면 `docs/notes.md`의 값을 다시 확인해야 한다.
- `re/`의 게임 파생물(exe 사본, 추출 스크립트, Ghidra 프로젝트, 디컴파일 결과)은 저장소에 넣지 않는다.
- 에이전트는 `%LOCALAPPDATA%\pikopark-agent\claude-config`의 전용 로그인을 쓴다. 사용자 설정, CLAUDE.md, 메모리는 섞이지 않는다.
