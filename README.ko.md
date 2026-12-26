# ⚾ Dugout Atlas v2.2

MLB 경기와 선수 데이터를 한 화면에서 탐색하는 Windows 데스크톱 앱입니다. 시즌 중에는 경기와 라인업을 확인하고, 비시즌에는 즐겨찾기 선수와 지난 시즌 기록을 비교할 수 있습니다.

리그 순위표에서 팀을 우클릭하면 시즌별 타자·투수 순위를 볼 수 있습니다. fWAR와 bWAR를 따로 비교하고 홈런·탈삼진 순위를 뒤집은 경기의 상세로 이동할 수 있습니다.

**[v2.2 변경 사항](docs/PATCH_v2.2.md)** · [English](README.md) · [사용 가이드](docs/USER_GUIDE.md) · [변경 내역](CHANGELOG.md) · [전체 릴리스](https://github.com/dhtjr1236-eng/dugout-atlas/releases)

**이 소스의 버전은 v2.2입니다.** 공개 배포판과 다를 수 있으므로 설치 전 릴리스 버전을 확인하세요.

[배트 트래킹](docs/BAT_TRACKING.md) · [다국어 선수 검색](docs/PLAYER_SEARCH_KO.md)

Windows 10/11 x64 · 설치판은 별도 Python이 필요 없습니다.

## 주요 기능

- **선수 프로필:** MLB 선수 사진, 요약 카드, 타격·투구 지표와 시즌별 추이.
- **Advanced Compare:** 선수 2~4명의 시즌을 각각 선택하고 지표와 백분위를 비교합니다. 비교표를 CSV로 저장할 수 있습니다.
- **Season Race:** 같은 시즌의 선수 A·B와 선택한 C까지 fWAR 또는 OPS 추이로 비교하고 애니메이션을 저장합니다.
- **경기와 라인업:** 경기 일정·점수·주자 상황과 선수별 기록을 확인합니다.
- **리플레이와 전술실:** 승부를 가른 순간을 투구 궤적으로 다시 보고, 같은 상황에서 작전별 승리확률을 비교합니다. [안내](docs/REPLAY_STRATEGY_KO.md)
- **오프시즌 홈:** 즐겨찾기 선수를 이름이나 팀으로 검색하고 저장된 시즌 기록을 둘러봅니다. 경기 목록은 접을 수 있습니다.
- **테마와 언어:** 라이트·다크 테마와 Neon 액센트, 한국어·영어·일본어를 지원합니다.

## Windows에서 v2.2 실행하기

- **소스 실행:** 프로젝트 전체 폴더나 압축을 푼 소스 폴더에서 Python 3.12 이상으로 `install.bat`을 한 번 실행한 뒤 `run.bat`을 실행하세요. 설치 스크립트가 가상환경을 만들고 테스트를 진행합니다.
- **로컬 설치판:** `DugoutAtlas-v2.2-Setup.exe`를 받았다면 앱을 먼저 종료한 뒤 설치 마법사의 안내를 따르세요. Python은 필요 없으며 사용자 데이터는 프로그램 폴더와 별도로 보관합니다.
- **공개판:** [GitHub 릴리스](https://github.com/dhtjr1236-eng/dugout-atlas/releases)에서 배포된 버전과 파일명을 확인하세요. 같은 빌드의 체크섬과 비교하는 방법은 [설치·패키징 안내](docs/WINDOWS_PACKAGING_GUIDE_KO.md)를 참조하세요.

통계와 경기 정보를 조회하려면 인터넷 연결이 필요합니다. 제공처의 응답에 따라 일부 기록이나 사진이 보이지 않을 수 있습니다.

## 데이터와 출처

Dugout Atlas는 MLB Stats API, FanGraphs, Baseball-Reference, Baseball Savant / Statcast를 사용합니다. 일부 출처가 실패해도 성공한 출처의 데이터는 계속 표시합니다.

저장 위치와 출처 동작은 [사용자 가이드](docs/USER_GUIDE.md)와 [아키텍처 문서](ARCHITECTURE.md)를 참고하세요.

---

MLB, FanGraphs, Baseball-Reference, Baseball Savant의 공식 클라이언트가 아닙니다.

## License / Attribution

[GPL-3.0-only](LICENSE) · [Author attribution and redistribution notice](NOTICE) · [Third-party rights](docs/RIGHTS.md).
