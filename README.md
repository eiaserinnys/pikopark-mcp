# pikopark-mcp

LLM 에이전트가 Steam판 PICO PARK(app 1509960)를 플레이하게 하는 실험 프로젝트다. Claude Code 에이전트 8개가 고양이를 한 마리씩 맡아, 서로 말을 주고받으며 협동해서 스테이지를 깬다.

## 현재 상태 (2026-12-01)

| 월드 | 상태 |
|---|---|
| 1 HELLO PICO PARK | 화면 텍스트를 스크린샷과 대조해 검증했다. 에이전트 8개가 1-1부터 1-4까지 이어서 클리어했다(아래 실행 기록) |
| 2 GO TOGETHER | 장치(밧줄, 낙하 블록, 전기선)를 측정해 텍스트에 반영했다. 스테이지 전체 대조와 에이전트 플레이는 아직 하지 않았다 |
| 3~12 | 분석하지 않았다. 처음 보는 물체는 텍스트에 "object"와 위치로만 나오고, 지형과 동작이 실제와 다를 수 있다 |

에이전트에게 주는 화면 텍스트가 정확한지는 월드 1에서만 확인했다. 다른 월드에서 에이전트를 돌리면 틀린 텍스트를 보고 판단하게 될 수 있다.

## 구성

```
native/proxy/   게임 폴더에 넣는 dinput8.dll 프록시 (C++, VS2022)
pikopark/       Python 패키지: 게임 연결, 화면 텍스트, MCP 서버, 협동 코디네이터
agent/          에이전트 실행 하네스와 시스템 프롬프트, 실행 기록(logs/)
tools/          게임 실행, 메뉴 이동, 조사, 영상 제작 스크립트
re/scripts/     Ghidra 헤드리스 스크립트
docs/           설계(multiagent.md)와 조사 기록(notes.md)
```

### 게임 연결: dinput8.dll 프록시

게임은 시작할 때 자기 폴더의 `dinput8.dll`을 읽어 들인다. 프록시를 이 이름으로 게임 폴더에 두면 게임이 직접 읽어 들이므로, 다른 프로세스에 코드를 주입할 필요가 없다.

- **프레임 게이트**: 게임을 멈춰 두고 요청한 프레임 수만큼만 진행한다. 멈춘 동안에는 게임 시계도 멈추므로, 같은 입력을 주면 같은 결과가 나온다.
- **녹화와 스크린샷**: 화면을 내보내는 `Present` 호출에서 화면을 읽어 ffmpeg로 인코딩한다. 진행한 프레임만 기록하므로 에이전트가 생각하는 시간은 영상에 기록되지 않는다.
- **가짜 컨트롤러**: Steam Input을 흉내 내서 컨트롤러 8개를 만든다. 실제 기기 없이 8인 로컬 플레이를 할 수 있다.
- **상태 읽기**: 클래스 정보(RTTI)로 물체를 구별하고, 현재 스테이지의 물체 목록을 JSON으로 돌려준다.
- **제어 통로**: 이름 있는 파이프 `\\.\pipe\pikoagent`로 한 줄 명령을 받고 한 줄로 답한다(`pause`, `step N`, `padbits`, `actors`, `shot`, `rec`, `read`, `write` 등).

### 화면 텍스트

에이전트는 스크린샷 대신 글로 된 화면 설명을 받는다(`pikopark/screen.py`). 원칙은 **화면에 보이는 것만, 보이는 그대로** 전하는 것이다.

- 지형과 물체는 카메라에 보이는 범위만 준다. 화면 끝에서 잘린 것은 보이는 부분만 주고, 화면 밖으로 이어진다고 적는다.
- 물체는 생김새로 부른다(door, key, switch, box, platform, bridge, pillar, white block, zigzag line). 그려진 숫자는 숫자 그대로 주고, 그 숫자가 무엇을 뜻하는지는 설명하지 않는다. 고양이에 가려진 숫자는 가려졌다고만 적는다.
- 그려지지 않는 것(접혀서 바닥 속에 있는 다리, 문에 들어간 열쇠, 장치를 잇는 보이지 않는 물체)은 주지 않는다.

지형과 물체 배치는 게임에 들어 있는 Lua 스테이지 스크립트를 실행해서 얻는다(`pikopark/stages.py`). 물체의 실제 위치, 그려지는 크기, 화면에 표시되는 숫자는 게임 메모리에서 읽는다.

### 협동 플레이

`agent/run_coop.py`는 에이전트 8개를 띄우고, `pikopark/coop.py`의 코디네이터가 게임을 진행한다. 자세한 설계는 `docs/multiagent.md`에 있다.

- 에이전트는 MCP 도구 `run_ticks`로 Lua 프로그램을 낸다. 프로그램의 `tick(t)` 함수가 매 프레임 자기 고양이의 버튼을 정한다.
- 게임은 8개 프로그램이 모두 제출됐을 때만 진행한다. 프로그램 하나는 60~300프레임 동안 실행되고, 끝나면 그 에이전트가 다음 프로그램을 낼 때까지 게임이 기다린다.
- 프로그램 안에서 `say("...")`로 말하면 모든 에이전트가 다음 결과에서 그 말을 받는다. `retry(true)`는 재시작 찬성이고, 5표가 모이면 스테이지를 다시 시작한다.
- 프로그램이 끝나면 에이전트는 그동안의 사건, 고양이들의 이동 경로, 다른 고양이가 한 말, 지금 화면 텍스트를 받는다.
- 스테이지를 깨면 메뉴에서 다음 스테이지를 골라 시작하고, 같은 세션으로 계속한다.

## 설치

필요한 것: Windows, Steam판 PICO PARK, Visual Studio 2022(C++, Build Tools도 된다), Python 3.12, Claude Code CLI, ffmpeg. 조사용으로 Ghidra 12와 JDK 25가 필요하다.

PC마다 경로가 다르므로 경로는 코드에 고정하지 않는다. 명령은 저장소 루트에서 실행한다.

| 대상 | 찾는 방법 |
|---|---|
| 게임 폴더 | `PIKOPARK_GAME_DIR` 환경 변수. 없으면 Steam 라이브러리(`libraryfolders.vdf`) 중 `appmanifest_1509960.acf`가 있는 곳 (`tools\gamedir.ps1`) |
| vcvars64.bat | `VCVARS64` 환경 변수. 없으면 vswhere로 찾는다 |
| Ghidra | `GHIDRA_INSTALL_DIR` 환경 변수. 없으면 `C:\Tools\ghidra_*` 중 최신 |
| Claude Code | `~\.local\bin\claude.exe`. 없으면 PATH의 `claude` |

```powershell
# 1. 프록시 빌드
native\proxy\build.bat

# 2. Python 환경
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. ffmpeg를 bin\ffmpeg.exe에 둔다 (녹화와 영상 제작에 쓴다)

# 4. 게임 exe에서 스테이지 스크립트를 추출한다 (re\lua가 생긴다. 게임이 업데이트되면 다시 한다)
New-Item -ItemType Directory -Force re\bin | Out-Null
Copy-Item (Join-Path (tools\gamedir.ps1) pico_park.exe) re\bin\
.\.venv\Scripts\python.exe tools\extract_lua.py

# 5. 에이전트 전용 Claude Code 설정 폴더에 로그인한다 (PC마다 한 번)
powershell -NoExit -File tools\agent_login.ps1
```

Claude 에이전트는 `%LOCALAPPDATA%\pikopark-agent\claude-config`의 전용 로그인을 쓴다. 사용자의 Claude Code 설정, CLAUDE.md, 메모리는 에이전트에게 전달되지 않는다.

협동 플레이에서 `deepseek-4.1`을 쓰려면 Windows 사용자 환경 변수 `PIKOPARK_DEEPSEEK_BASE_URL`과 `PIKOPARK_DEEPSEEK_API_KEY`를 설정한다. 이 자리는 Claude Code CLI로 DeepSeek 호환 엔드포인트에 접속한다.

### Codex와 agy(Gemini) 자리

`astra`, `sol`, `terra`(Codex CLI)와 `carbon`, `neon`(agy)은 Windows의 하네스가 `wsl.exe`로 WSL에서 띄운다. WSL에는 로그인한 `codex`, `agy`와 MCP 중계용 Python 환경이 필요하고, WSL에서 Windows의 `127.0.0.1`에 접속할 수 있어야 한다(미러 네트워킹).

```bash
# WSL에서, 저장소 루트(/mnt/<드라이브>/...)에서 한 번
python3 -m venv .venv-wsl
.venv-wsl/bin/pip install "mcp<2"
```

| Windows 환경 변수 | 기본값 |
|---|---|
| `PIKOPARK_WSL_DISTRO` | `Ubuntu` |
| `PIKOPARK_WSL_PY` | `<WSL의 저장소 경로>/.venv-wsl/bin/python` |
| `PIKOPARK_CODEX` | `codex` |
| `PIKOPARK_AGY` | `agy` |

`coop_start.ps1`은 지금 셸에서 정한 환경 변수를 넘기지 않으므로, 기본값을 바꾸려면 Windows 사용자 환경 변수로 둔다.

## 실행

### 게임 띄우기

```powershell
# 프록시 DLL을 게임 폴더에 복사하고 게임을 실행한다 (exe를 직접 실행한다)
tools\restart_game.ps1

# 8인 게임을 시작해 원하는 스테이지로 간다 (인원, 월드, 스테이지)
.\.venv\Scripts\python.exe tools\goto_stage.py 8 1 1
```

**게임을 Steam 경유(`steam://rungameid`)로 띄우면 안 된다.** Steam 오버레이가 프록시와 같은 `Present` 함수를 가로채서 서로 호출을 되풀이하다가 게임이 꺼진다. `tools\restart_game.ps1`은 `SteamAppId` 환경 변수를 넣고 exe를 직접 실행한다.

뒤쪽 스테이지를 아직 플레이할 수 없으면 `tools\save_unlock.py`로 세이브 파일을 고쳐 모든 월드를 플레이할 수 있게 한다. 게임을 끈 상태에서 실행해야 하고, 원래 세이브는 `re\save\`에 백업된다(`--restore`로 되돌린다).

### 에이전트 8개의 협동 플레이

```powershell
# 1-1부터 시작해 4스테이지를 깨면 멈춘다. 모델은 페이블, 오퍼스, 소넷, 하이쿠 2개씩 무작위 배정
tools\coop_start.ps1 --mix "fable:2,opus:2,sonnet:2,haiku:2" --until-clears 4 --time-limit 60

# 8모델을 P1부터 한 마리씩
tools\coop_start.ps1 --models "fable,opus,sonnet,astra,sol,terra,carbon,neon" --until-clears 4 --time-limit 60

# deepseek-4.1도 모델로 지정할 수 있다
tools\coop_start.ps1 --models "fable,opus,sonnet,astra,terra,carbon,neon,deepseek-4.1" --until-clears 4 --time-limit 60

# 도중에 멈추기 (진행 중인 턴은 최대 3분 기다린다)
tools\coop_stop.ps1
```

- `coop_start.ps1`은 실행을 별도 프로세스로 띄운다. 콘솔 출력은 `agent\logs\coop-console.log`에 기록되고, 실행 폴더 경로는 `agent\logs\coop-latest.txt`에 적힌다.
- 주요 옵션(`agent\run_coop.py`):

| 옵션 | 뜻 |
|---|---|
| `--mix fable:2,opus:2,...` | 모델별 인원. 8마리에 무작위로 배정한다 |
| `--models m1,...,m8` | 고양이별 모델을 직접 지정한다 |
| `--until-clears N` | N스테이지를 깨면 멈춘다 |
| `--time-limit MIN` | 게임 시간 상한(분). 에이전트가 생각하는 시간은 포함하지 않는다 |
| `--continue RUN_DIR --note "..."` | 이전 실행의 에이전트 세션을 이어서 진행한다 |
| `--no-record` | 녹화하지 않는다 |

진행 상황은 오버레이로 볼 수 있다. 게임 창 위에 게임 시간과 고양이별 모델, 상태, 마지막 발언을 띄우며, 게임 창이 맨 앞에 있을 때만 보인다.

```powershell
.\.venv\Scripts\pythonw.exe tools\coop_overlay.py
```

### 에이전트 하나로 플레이

에이전트 하나가 8마리를 모두 조종한다(MCP 도구 `state`, `run_ticks`, `look`, `retry`, `next_stage`).

```powershell
.\.venv\Scripts\python.exe agent\run_agent.py "1-1을 클리어해줘" --model opus
```

## 영상 만들기

협동 실행은 기본으로 녹화되어 실행 폴더의 `video.mp4`로 남는다. 게임이 진행된 프레임만 기록되므로, 에이전트가 생각한 시간은 영상에 기록되지 않는다.

`tools\coop_video.py`는 녹화에 말풍선(고양이 색)과 고양이별 모델 이름을 입힌다.

```powershell
# 실행 전체
.\.venv\Scripts\python.exe tools\coop_video.py agent\logs\coop-20261130-142339 --out world1.mp4

# 구간만 (video.mp4 기준 초). 스테이지별 구간은 아래 "실행 기록 확인"의 방법으로 구한다
.\.venv\Scripts\python.exe tools\coop_video.py agent\logs\coop-20261130-142339 --start 323.8 --end 736 --out 1-4.mp4
```

말풍선은 말한 고양이 머리 위에 뜨고, 고양이가 움직이면 천천히 따라간다. 고양이가 순간이동처럼 멀리 옮겨 가면 말풍선은 따라가지 않고 원래 위치에 머문다. 영상 파일은 저장소에 올리지 않는다.

### 롱폼 편집

`tools\longform.py`는 편집표(JSON)대로 녹화를 잘라 이어 1920x1080 가로 영상을 만든다. 말풍선은 말한 고양이를 꼬리로 가리키며, 오른쪽 아래 `pip_box`는 나중에 얹을 화면(PIP)을 위해 비워 둔다. 소리는 넣지 않는다.

```powershell
.\.venv\Scripts\python.exe tools\longform.py edit.json                  # edit.mp4 와 edit.timeline.json
.\.venv\Scripts\python.exe tools\longform.py edit.json --out final.mp4
.\.venv\Scripts\python.exe tools\longform.py edit.json --stills 4,5,15 --stills-dir shots   # 그 초의 화면만 PNG로
```

```json
{
  "run": "agent/logs/coop-20261130-142339",
  "fps": 60,
  "pip_box": [1408, 688, 480, 360],
  "segments": [
    {"from": 2377, "to": 2640},
    {"from": 2590, "to": 2640, "speed": 0.5, "tag": "다시 보기 x0.5"},
    {"hold": 2630, "sec": 1.0, "tag": "일시정지"}
  ],
  "lines": [{"said": 8}, {"said": 9, "sec": 3.0, "text": "내가 먼저 뛸게!"}, {"said": 10, "seg": 1}]
}
```

- `run`: 실행 기록 폴더(절대 경로 또는 편집표 기준 상대 경로). `fps`(기본 60)와 `pip_box`(`[x, y, 폭, 높이]`)는 생략할 수 있다.
- `segments`: 차례로 이어 붙인다. 재생은 게임 프레임 `from` 이상 `to` 미만을 `speed`배(0.25~4, 기본 1)로, 정지는 프레임 `hold`를 `sec`초 동안 보인다. `tag`는 그 구간의 왼쪽 위 배지다.
- `lines`: `"all"`(모든 대사) 또는 목록. `said`는 `events.jsonl`의 대사 순번(0부터)이다. `text`를 주지 않으면 원문에서 말한 고양이의 별명 접두를 뗀다. `sec`를 주지 않으면 2.5초 + 글자당 5/60초 동안 보인다. 대사는 그 프레임이 처음 재생될 때 뜨며, `seg`(구간 번호, 0부터)를 주면 그 재생 구간에서 뜬다. `seg`를 준 대사의 프레임이 그 구간의 `from`보다 앞서면 구간 첫머리에 뜬다(녹화 시작 전에 한 첫 대사를 살릴 때 쓴다). 재생되지 않는 대사(`seg` 없이 첫 구간보다 앞선 프레임 포함)는 `timeline.json`의 `dropped`에 남는다.
- 말풍선은 셋까지 항상 보인다. 더 많아 자리가 없으면 오래된 것부터 숨긴다.
- ffmpeg는 환경 변수 `PIKOPARK_FFMPEG`, `bin\ffmpeg.exe`, PATH 순으로 고른다. 글꼴은 `PIKOPARK_FONT`, `PIKOPARK_FONT_BOLD`, 맑은 고딕 순이다.

### 소리와 PIP 입히기

`tools\longform_mix.py`는 `longform.py`가 만든 소리 없는 영상과 `timeline.json`에 배경 음악, 에이전트 더빙, 해설을 섞고 `pip_box`에 PIP 화면을 얹는다. 음원과 영상은 저장소에 넣지 않는다.

```powershell
.\.venv\Scripts\python.exe tools\longform_mix.py mix.json                      # mix.mp4 (--out으로 이름 지정)
.\.venv\Scripts\python.exe tools\longform_mix.py mix.json --out final.mp4 --report --stems stems
```

```json
{
  "video": "edit.mp4",
  "timeline": "edit.timeline.json",
  "bgm": [{"file": "bgm/hands.ogg", "loop": true, "until": 60.0}, {"file": "bgm/bounds.ogg", "at": 60.0, "loop": true}],
  "dub": [{"said": 8, "file": "dub/p3.wav"}, {"said": 9, "file": "dub/p1.wav", "offset": 0.3, "gain_db": 2}],
  "voice": [{"file": "voice/intro.wav", "at": 0.5}, {"file": "voice/laugh.wav", "said": 9, "offset": 1.2},
            {"file": "voice/shout.wav", "seg": 1}],
  "pip": {"idle": "pip/idle.mp4", "clips": [{"file": "pip/intro.mp4", "at": 0.5}, {"file": "pip/shout.mp4", "seg": 1}]},
  "levels": {"bgm": -32}
}
```

- 경로는 절대 경로 또는 MIX.json 기준 상대 경로다. `bgm`, `dub`, `voice`, `pip`는 필요 없으면 생략한다.
- `bgm`: `at`(출력 초, 기본 0)부터 `until`(출력 초, 기본 끝)까지 파일의 `from`초(기본 0)부터 튼다. `loop`면 `from`부터 파일 끝까지를 되풀이한다.
- `dub`: `said` 대사가 뜨는 시각 + `offset`에 튼다. `timeline.json`의 `lines`에 없는 대사면 오류로 끝난다.
- `voice`와 `pip.clips`의 시각은 `at`(출력 초), `seg`(구간 번호의 시작), `said`(대사가 뜨는 시각) 중 하나만 적고 `offset`초를 더할 수 있다.
- 클립마다 통합 음량을 재어 층 목표에 맞춘 뒤 `gain_db`를 더한다(너무 짧거나 조용하면 이득 0). 해설과 더빙이 나오는 동안 배경 음악을, 해설이 나오는 동안 더빙을 낮춘다. 섞은 전체에 이득 하나를 걸고 `true_peak` 아래로 제한해 `final` LUFS(±0.5)에 맞춘다. 말이 드문 영상은 이 이득이 커져 리미터가 큰 소리를 더 깎고 배경 음악이 그만큼 커진다.
- `levels`의 기본값: `voice` -16, `dub` -22, `bgm` -30 (LUFS), `duck_bgm_db` -8, `duck_dub_db` -6, `ramp` 0.2 (초), `final` -14 (LUFS), `true_peak` -1.0 (dBTP). 바꿀 것만 적는다.
- `pip`: `idle`(영상은 처음부터 끝까지 반복, 그림은 고정) 위에 `clips`를 그 시각에 덮는다. 화면은 상자를 꽉 채우게 키워 가운데를 쓴다. `box`(`[x, y, 폭, 높이]`, 기본 `timeline.json`의 `pip_box`), `radius`(기본 28), `border`(기본 6), `border_color`(기본 `[255, 255, 255]`)를 바꿀 수 있다.
- `--report`: 최종과 층별 음량, 최종 true peak, 클립별 시작과 끝 초를 출력하고 `<out>.mix.json`에도 쓴다. `--stems`: 리미터를 걸기 전의 `voice.wav`, `dub.wav`, `bgm.wav`를 폴더에 쓴다.
- ffprobe는 ffmpeg와 같은 폴더에 있어야 한다.

## 실행 기록 확인

실행마다 `agent\logs\coop-<시각>\` 폴더가 생긴다. 저장소에는 월드 1을 이어서 클리어한 실행 `coop-20261130-142339`가 들어 있다(영상 제외).

| 파일 | 내용 |
|---|---|
| `config.json` | 고양이별 모델, 시드, 옵션, 시작 프레임, 녹화 시작 프레임, 세션 ID |
| `summary.json` | 끝난 이유, 클리어 수, 게임 시간과 실제 시간, 에이전트별 턴 수와 비용(비용은 Claude만) |
| `timeline.txt` | 프로그램 제출, 결과, 발언, 사건을 시간순으로 적은 읽기용 기록 |
| `chat.txt`, `chat.srt` | 발언만 모은 것. `.srt`는 `video.mp4`와 시간이 맞는 자막이다 |
| `events.jsonl` | `timeline.txt`와 같은 내용의 기계용 기록 |
| `frames.jsonl` | 매 프레임의 버튼 입력, 카메라, 고양이 위치 |
| `agents\P1.txt` ~ `P8.txt` | 에이전트별 턴: 받은 메시지, 에이전트가 쓴 글, 낸 프로그램, 받은 결과 |
| `agents\P1.jsonl` ~ `P8.jsonl` | 각 CLI의 원본 JSON 출력 |

스테이지 경계는 `events.jsonl`의 `stage` 기록과 "stage cleared" 사건에서 찾는다. 그 프레임 번호를 영상 시각으로 바꾸려면 `(프레임 - rec_frame0) / 60`초로 계산한다(`rec_frame0`은 `config.json`에 있다).

```powershell
# 발언만 보기
Get-Content agent\logs\coop-20261130-142339\chat.txt -Encoding UTF8

# 비용과 결과 요약
Get-Content agent\logs\coop-20261130-142339\summary.json -Encoding UTF8
```

월드 1 클리어 실행의 요약: 게임 시간 11분, 실제 시간 123분, 비용 $90.9, 재시작 투표 0회. 1-4에서 시간이 가장 오래 걸렸다(게임 시간 6.9분, 실제 시간 83분).

## 조사 도구

새 월드를 텍스트로 옮길 때 쓰는 도구들이다. 결과는 `scratch\`에 저장되며 저장소에는 올리지 않는다.

| 도구 | 하는 일 |
|---|---|
| `tools\census_stage.py 2-1 2-2 ...` | 스테이지를 열어 실제 물체 목록, 스크린샷, 화면 텍스트, 스크립트와의 대조를 저장한다 |
| `tools\stage_survey.py W S` | 고양이를 옮겨 가며 스테이지 끝까지 화면을 넘기고, 화면마다 스크린샷과 텍스트를 함께 담은 HTML 보고서를 만든다 |
| `tools\survey_world.py W` | 한 월드의 조사 보고서를 한 장으로 묶는다 |
| `tools\autoplay.py 1 S` | 스크립트로 8마리를 조종해 1-2~1-4를 깨면서, 진행 중 화면과 텍스트를 저장한다 |

## 주의

- 메모리 오프셋은 Steam 빌드 26070852 기준이다. 게임이 업데이트되면 `docs/notes.md`의 값을 다시 확인해야 한다.
- 게임에서 나온 파일(exe 사본, 추출한 Lua 스크립트, Ghidra 프로젝트, 세이브 백업)은 저장소에 넣지 않는다(`re/`는 `.gitignore`에 있다).
- 에이전트 실행은 실제 모델 호출 비용이 든다. 월드 1 네 스테이지를 깨는 데 약 $91이 들었다.
