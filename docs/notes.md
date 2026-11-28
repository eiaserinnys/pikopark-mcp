# 조사 기록

PICO PARK Steam 빌드 26070852(2026-11 기준) 에서 확인한 것. 오프셋은 이 빌드 기준.

## 엔진

- 자체 C++ 엔진(toybox / crayon), 64비트, D3D9, DirectInput8(키보드), Steam Input(패드), Lua 5.3.1 정적 링크, Box2D.
- RTTI가 남아 있어 클래스 이름으로 객체를 판별할 수 있다.
- 스테이지 정의는 Lua 스크립트로 exe 안에 평문으로 들어 있다(같은 파일이 여러 벌, 일부는 잘림. 주소가 앞선 온전한 사본을 쓴다).
- 프레임: 60fps, 수직 동기로 속도를 맞추고 `Sleep`은 쓰지 않는다. 로직은 QPC로 잰 경과 시간이 1/60초 쌓일 때마다 돈다(그래서 한 프레임씩 진행할 때는 가상 시계가 필요했다).
- 화면은 `IDirect3DSwapChain9::Present`로 내보낸다(`IDirect3DDevice9::Present` 아님).

## 입력

- 패드: `SteamInput001`(SDK 1.47 무렵, 함수 35개). 액션 세트 `GameControls`, 디지털 액션 등록 순서:
  Select(점프/결정) Cancel Up Down Left Right Menu(Start) SubMenu PageLeft PageRight Skill. 아날로그 액션 없음.
- 패드 i ↔ 고양이: 0 파랑, 1 빨강, 2 노랑, 3 초록, 4 주황, 5 분홍, 6 보라, 7 흰색.
- 키보드 2인(패드 없을 때): 1P WASD, 2P 방향키. 메뉴는 1P 키(A/D, Space).
- 패드가 있으면 타이틀은 "PRESS START BUTTON"(패드 Menu로 연다). 8인 게임을 한 번 시작한 뒤 메뉴는 패드 입력을 받는다.
- 스테이지 안 일시정지 메뉴(Menu): RETURN GAME / RETRY / LEVEL SELECT / MAIN MENU / TITLE.

## 메모리

```
[image+0xB9A038]  SeqManager
SeqManager +0x08  현재 Seq (SeqTitle, SeqMainMenu, SeqWorldSelect, SeqStage, ...)
Seq 안의 SideActionStage 포인터: SeqStage +0x90, SeqTitle +0x1328 (Seq 객체에서 SideActionStage를 가리키는 값을 찾아 쓴다)
SideActionStage +0xA0/+0xA4  카메라 왼쪽/위 (월드 단위)
SideActionStage +0x130       액터 고리 머리 배열 (그룹 0 물체, 1 플레이어, ...)
```

액터 공통

| 오프셋 | 내용 |
|---|---|
| +0x00 | vtable (RTTI 클래스) |
| +0x14 | 이름 (char[]) |
| +0x44, +0x48 | x, y (float, y는 발 기준, 아래로 증가) |
| +0x58 | 그룹 소유자 (stage+0x128) |
| +0x60 / +0x68 | 다음 / 이전 (원형 연결 리스트) |
| +0x78 | 스테이지 |
| +0x3C4 / +0x3D0 | 부품(스프라이트 등) 개수 / 배열 |

클래스별

| 클래스 | 오프셋 | 내용 |
|---|---|---|
| SideActionPlayer | +0x110, +0x114 | vx, vy |
| | +0x370 | 좌우 배율 (1 오른쪽, -1 왼쪽) |
| | +0x408 | 상태 객체 (Default / Clear(문 안) / Dead / Plane / Null) |
| | +0x410 | 상태 번호 (2 기본, 4 문 안) |
| SideActionGoal | +0x3F8 | 1 = 열림 |
| SideActionSwitch | +0x404 | 비트 2 = 눌림 |

들고 있는 열쇠는 그 고양이 머리 위(x −16, y −48)에 그려진다.

## 물리 (측정)

- 걷기 3/프레임, 몸 32 x 46, 서로 막히고 머리 위에 설 수 있다.
- 점프 높이: 1프레임 23, 10프레임 74, 20프레임 이상 79(최대). 최대 점프 체공 약 34프레임.
- 화면 밖으로 나간 고양이는 화면 안으로 되돌려진다(카메라가 무리를 따라감).

## 스테이지 스크립트

- `createTable` 항목: `{ 0, 조건, 클래스, 이름, x, y, 매개변수... }`. 조건 0 = 항상, -k = 인원 k 이하일 때, +k = k 이상일 때.
- 무게로 움직이는 상자/발판에 그려지는 숫자: 무게 w가 양수면 올림(w x 인원 / 100), 음수면 인원 + w. (1-1, 1-2, 1-4 화면과 일치)
- `map.table`은 열 우선(한 줄 = 한 열, 위에서 아래). 인원별 표(`table4/6/8`)가 있는 스테이지도 있다.
- exe에 온전한 사본이 없는 스테이지: time_limit01, bowwow01, traffic_light01 (메모리의 타일맵에서 읽을 예정).

## 에이전트 실행 기록

- 1-1: Opus 5.5, 43턴. 5층 탑으로 구덩이를 건너 스위치로 다리를 펴고, 탑으로 열쇠, 리프트로 문까지.
- 1-2, 1-3: 같은 세션에서 클리어.
- 1-4: 장치(왕복 발판, 왕복 벽, 숫자 발판 두 개)가 많아 길어짐. 화면 정보만 주는 방식으로 바꾼 뒤 숫자 "6"의 뜻(6마리 미만이면 올라감)과 "버티면 벽이 느려진다"를 에이전트가 스스로 찾아냄. 네트워크 장애로 세션이 끊겨 미완료.
