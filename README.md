# 연이음

**연암공과대학교 학생자치기구의 자료·예산·권한과 연도별 인수인계를 한 포털에서 관리하는 서비스**

[![Repository quality](https://github.com/Destiny-star03/yeonieum/actions/workflows/quality.yml/badge.svg?branch=main)](https://github.com/Destiny-star03/yeonieum/actions/workflows/quality.yml)
![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.162-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-7-3178C6?logo=typescript&logoColor=white)
![AWS](https://img.shields.io/badge/AWS-Learner%20Lab-FF9900?logo=amazonwebservices&logoColor=white)
![CloudFormation](https://img.shields.io/badge/IaC-CloudFormation-E7157B?logo=amazonwebservices&logoColor=white)

2026년 AWS 수업 개인 프로젝트 · 2026년 12월 발표

| 발표 | 영상 | 문서 |
| --- | --- | --- |
| [슬라이드 (웹)](https://destiny-star03.github.io/yeonieum-slides/) · [PDF](docs/presentation/yeonieum-slides.pdf) | [시연 (1:56)](docs/presentation/demo.webm) · [구조 설명 (1:57)](docs/presentation/architecture-tour.webm) | [발표 대본](docs/presentation/yeonieum-speaker-script.md) · [3계층 설계](docs/AWS_LEARNER_LAB_ARCHITECTURE.md) |

## 왜 만들었나

학생자치기구는 해마다 임원이 바뀝니다. 다음 임원은 이전 임원에게 연락해 파일을 찾거나, 개인 저장소에 있던 자료를 매년 다시 복사해야 했습니다.

연이음은 자료·예산·기록의 주인을 **사람이 아니라 단체**로 둡니다. 임기가 끝나면 권한만 사라지고, 자료와 기록은 단체에 남아 다음 임원이 이어받습니다.

## 한눈에 보기

AWS Academy **Learner Lab**에 3계층 구조로 배포하고, 아래 결과를 랩에서 직접 확인했습니다(2026-12-15, us-east-1). 사람이 직접 늘린 인스턴스는 결과에 넣지 않았습니다.

| 확인한 것 | 결과 |
| --- | --- |
| 오토 스케일링 | 초당 10건 20분 → CloudWatch 경보가 정책을 실행해 **1 → 2대**, 12,011건 성공 · 실패 0 |
| 폭주 차단 | 초당 80건 3분 → API Gateway가 한도 초과 **5,272건을 429로 차단**, 서버 5xx 0 |
| 메시징 | 자료 72개 업로드 → SNS 72 → SQS 2곳 144 → 처리 72, **DLQ 0**, 중복 메시지 무시 |
| 큰 파일 | API Gateway 10 MB 한도를 넘는 **57.2 MB**를 S3로 직접 전송, SHA-256 일치 |
| 복구 | RDS 스냅샷 복원 약 6분, 데이터 수 일치 · S3 버전으로 지운 파일 복원 |

![CloudWatch 대시보드: 서버당 요청 수, Auto Scaling 용량, 정상 서버 수, 요청·5xx](docs/presentation/screenshots/cloudwatch-console.png)

## 아키텍처

![AWS Learner Lab 3계층 구성도](docs/images/aws-learner-lab-architecture.svg)

| 계층 | 서비스 |
| --- | --- |
| 표현 | API Gateway HTTP API(HTTPS 입구) + VPC Link, EC2 안의 Caddy가 React 화면 제공 |
| 애플리케이션 | 내부 ALB, EC2 Auto Scaling(1~2대, 요청 수 목표 추적), FastAPI, Lambda(활동 기록) |
| 데이터 | RDS PostgreSQL(프라이빗 서브넷), DynamoDB(일정 캐시·활동 기록), S3(자료·증빙, 비공개·버전 관리) |
| 통합 | SNS → SQS(+DLQ), Transactional Outbox |
| 운영 | CloudFormation(base·compute·activity 스택), CloudWatch 경보·대시보드, Secrets Manager, Systems Manager, NAT Gateway |

템플릿은 [`infra/aws-academy/learner-lab/`](infra/aws-academy/learner-lab/)에 있습니다.

### 랩의 제약에 맞춘 설계

| 랩의 제약 | 택한 방법 |
| --- | --- |
| CloudFront 사용 불가(랩에서 호출해 거부 확인) | API Gateway 기본 도메인으로 HTTPS 제공, 로그인·권한은 앱이 처리 |
| IAM 역할 생성 불가 | `LabRole`·`LabInstanceProfile`과 보안 그룹끼리 연결 |
| API Gateway 요청 10 MB 한도 | 서버가 권한을 확인한 뒤 S3 Presigned URL로 직접 주고받기 |
| 세션이 끝나도 RDS·NAT·ALB 과금 | 상시 스택(base)과 시연 때만 만드는 스택(compute) 분리 |
| GPU·Bedrock 없음 | 학교 LLM 서버(OpenAI 호환 API)에 요약 요청 |

## 기능

[![시연 영상 첫 화면. 누르면 영상이 열립니다](docs/presentation/demo-poster.png)](docs/presentation/demo.webm)

시연 영상은 아래 여섯 기능을 순서대로 보여 줍니다. 화면은 모두 가상 계정과 가상 자료입니다.

| 기능 | 내용 | 화면 |
| --- | --- | --- |
| 조직·권한 | 담당 선생님 → 단체 대표 → 하위 담당자 순서로 역할과 임기를 부여합니다. 임기가 끝나도 자료는 단체에 남습니다. | [보기](docs/presentation/screenshots/feature-roles.png) |
| 캘린더 | 단체 일정과 반복 일정을 관리하고, 학교 학사일정을 읽기 전용으로 자동 반영합니다. | [보기](docs/presentation/screenshots/feature-calendar.png) |
| 자료실 | 연도 → 단체 → 폴더 순서로 자료를 정리합니다. 개인 보관과 단체 공유를 나누고 버전을 남깁니다. | [보기](docs/presentation/screenshots/feature-library.png) |
| AI 자료 찾기 | 질문한 사람이 지금 열람할 수 있는 자료만 찾아 요약합니다. 영수증과 개인정보는 요약하지 않습니다. | [보기](docs/presentation/screenshots/feature-ai.png) |
| 인수인계 | 다음 임원에게 업무·자료를 메일처럼 보내고, 받은 사람의 확인을 기록합니다. | [보기](docs/presentation/screenshots/feature-handover.png) |
| 예산·정산 | 단체별 연간·행사 예산, 실제 지출과 증빙, 잔액, 선생님의 전체 정산을 관리합니다. | [보기](docs/presentation/screenshots/feature-budget.png) |

**권한은 매 요청마다 서버가 판단합니다.** 화면에서 버튼을 숨기는 것과 별개로, 모든 API와 파일 링크 발급에서 조직 범위, 현재 역할·임기, 자료 상태를 DB에서 다시 확인합니다. 다른 단체 계정이 자료 링크를 요청하면 404를 받습니다.

## 문제 해결 기록

랩에서 실제로 부딪힌 문제와 해결 방법입니다. 자세한 기록은 [3계층 설계 문서](docs/AWS_LEARNER_LAB_ARCHITECTURE.md)의 진행 상태와 알려진 한계에 있습니다.

<details>
<summary><b>10 MB가 넘는 파일이 API Gateway에서 거절됨</b> → S3 Presigned URL로 직접 전송</summary>

- **문제**: 처음에는 업로드·다운로드를 API가 중계했습니다. API Gateway HTTP API는 요청·응답이 10 MB로 제한되어 큰 발표 자료가 올라가지 않았습니다.
- **해결**: 업로드 세션을 등록하면 서버가 정확한 크기로 제한한 5분짜리 Presigned POST를 줍니다. 브라우저가 S3 임시 위치에 직접 올리면, 서버가 크기·SHA-256·형식을 다시 확인한 뒤 정식 위치로 옮깁니다. 다운로드도 권한을 확인한 뒤 2분짜리 서명 링크로 303 리다이렉트합니다.
- **확인**: 57.2 MB·26.8 MB 자료를 올리고 내려받아 원본과 SHA-256이 같았습니다. 다른 단체 계정은 링크를 받지 못했습니다(404).

</details>

<details>
<summary><b>EC2가 2대일 때 같은 알림이 두 번 나갈 수 있음</b> → Outbox + <code>FOR UPDATE SKIP LOCKED</code></summary>

- **문제**: 자료 변경과 SNS 발행을 따로 하면, 둘 중 하나만 성공하거나 서버 2대가 같은 이벤트를 각각 발행할 수 있습니다.
- **해결**: 자료 변경과 같은 트랜잭션에 이벤트를 기록하고(Transactional Outbox), 발행기는 미발행 이벤트를 `FOR UPDATE SKIP LOCKED`로 가져옵니다. 메시지에는 이벤트 ID와 종류만 넣어 자료 제목이 RDS 밖으로 나가지 않게 했습니다. 소비자는 처리한 뒤에만 메시지를 지우고, 고유 제약으로 중복 전달을 한 건으로 만듭니다. 다섯 번 실패하면 DLQ로 옮기고 경보를 울립니다.
- **확인**: PostgreSQL에서 동시 발행기 2개가 각 이벤트를 한 번씩만 보냈습니다. 랩에서 72건 발행, DLQ 0, 같은 이벤트를 다시 보내도 활동 기록은 1건이었습니다.

</details>

<details>
<summary><b>CloudFormation 스택 생성 실패 후 롤백이 멈춤</b> → 실패 시 보존하고 원인부터 확인</summary>

- **문제**: SQS 큐 정책 한 문장에 큐 두 개를 넣었습니다. SQS는 문장마다 리소스를 하나만 받는데 cfn-lint는 이를 잡지 못했습니다. 롤백 중에는 시작 중인 RDS가 스냅샷을 만들 수 없고, 릴리스 버킷이 비어 있지 않아 롤백이 멈췄습니다.
- **해결**: 큐마다 정책을 따로 두었습니다. 이후 스택은 `--on-failure DO_NOTHING`으로 만들고, 원인을 본 뒤 직접 정리합니다.

</details>

<details>
<summary><b>Instance Refresh가 랩 권한(SCP)에 거부됨</b> → 용량을 잠시 늘려 교체</summary>

- **문제**: 새 릴리스를 반영하려고 Instance Refresh를 실행했지만 랩의 SCP가 거부했습니다.
- **해결**: 최소·원하는 용량을 잠시 2로 올려 새 인스턴스를 띄우고, 정상이 된 뒤 이전 인스턴스를 뺐습니다. 이렇게 사람이 바꾼 용량은 오토 스케일링 결과로 세지 않았습니다.

</details>

<details>
<summary><b>경보 판단 구간에 부하가 아닌 요청이 섞임</b> → 측정 결과를 있는 그대로 구분</summary>

- **문제**: 경보는 3분 연속 기준 초과로 판단합니다. 판단 구간(07:12~07:14 UTC) 중 앞 2분은 부하 스크립트가 아니라 자료 72개 업로드와 열람 확인 요청이었습니다.
- **해결**: 결과의 출처를 CloudWatch와 Auto Scaling 활동 기록으로 정하고, 발표에서도 "부하 1분 만에 늘었다"고 말하지 않았습니다. 활동 기록의 원인 칸에 "경보가 정책을 실행"이라고 남은 것만 결과로 셌습니다.

</details>

<details>
<summary><b>AWS에서 학교 LLM 호출이 403</b> → 본문 발췌로 대체</summary>

- **문제**: 학교 LLM 서버 앞의 Cloudflare가 AWS 리전에서 온 요청을 봇 확인으로 막았습니다(한국 PC에서는 정상 인증 단계까지 도달).
- **해결**: 키는 Secrets Manager → EC2 읽기 전용 파일로만 전달하고, 요약 모델을 부를 수 없으면 관련 자료의 본문 발췌를 보여 줍니다. 학교 서버가 NAT 공인 IP를 허용하면 바로 요약으로 바뀝니다.

</details>

## 부하 시험 방법

[`infra/aws-academy/scaling-demo.py`](infra/aws-academy/scaling-demo.py)가 API Gateway 주소로 `GET /index.html`을 일정한 속도로 보냅니다. DB를 거치지 않는 화면 파일이라 ALB가 세는 서버당 요청 수만 올라갑니다. 고정된 일정표와 연결 30개로 미국 동부까지의 왕복 지연과 상관없이 속도를 유지하고, 한 분에 실패가 10건을 넘으면 스스로 멈춥니다. 접속 주소는 API Gateway, CloudFront, 로컬만 받습니다. 절차와 판정 규칙은 [오토 스케일링 시연](docs/AWS_ACADEMY_SCALING_DEMO.md)에 있습니다.

```powershell
python infra/aws-academy/scaling-demo.py https://<api-id>.execute-api.us-east-1.amazonaws.com --rate 10 --minutes 10
```

| 서버당 요청 수와 경보 | 용량과 정상 서버 수 |
| --- | --- |
| ![CloudWatch 서버당 요청 수 그래프](docs/presentation/screenshots/scaling-alarm.png) | ![CloudWatch 용량 그래프](docs/presentation/screenshots/scaling-capacity.png) |

## 기술 스택

| 영역 | 사용 기술 |
| --- | --- |
| 백엔드 | Python 3.11, FastAPI, Pydantic, psycopg(PostgreSQL), Argon2id 비밀번호 해시, boto3 |
| 프런트엔드 | React 19, TypeScript, Vite |
| 데이터 | 로컬 SQLite, AWS RDS PostgreSQL 17, DynamoDB, S3 |
| 인프라 | CloudFormation, EC2 Auto Scaling, ALB, API Gateway, Lambda, SNS·SQS, Docker, Caddy |
| 테스트·CI | pytest, Playwright, pre-commit, GitHub Actions |

## 로컬에서 실행

Windows PowerShell, 저장소 루트에서 실행합니다. Node 24·Python 3.11에서 확인했습니다. 처음 실행하면 가상 단체·계정이 담긴 SQLite DB(`local-data/`, Git 제외)를 만듭니다.

```powershell
python -m venv apps/api/.venv
.\apps\api\.venv\Scripts\python.exe -m pip install -r apps/api/requirements-lock.txt
npm.cmd ci --prefix apps/web

# 터미널 1
.\apps\api\.venv\Scripts\python.exe -m uvicorn yeonieum.main:create_app --factory --app-dir apps/api/src --host 127.0.0.1 --port 8000
# 터미널 2
npm.cmd run dev --prefix apps/web
```

화면은 http://127.0.0.1:5173 입니다. 가상 계정, 시연 순서, 검사 명령은 [실행·시연 가이드](docs/PROTOTYPE.md)에 있습니다. 실제 학교 개인정보와 자료는 넣지 않습니다.

## 테스트

푸시할 때마다 GitHub Actions가 다섯 작업(`api-tests`, `web-checks`, `repository-checks`, `git-policy`, `sandbox-images`)을 실행합니다. `main`·`develop`은 PR과 네 가지 필수 검사를 통과해야 바뀝니다.

- API·권한 통합 테스트: `apps/api/tests` (pytest). AWS·LLM·메일은 가짜 부품으로 대신합니다.
- 브라우저 흐름 테스트: `tests/e2e` (Playwright). 테스트마다 새 DB를 씁니다.
- 규칙·스크립트 단위 테스트: `tests/unit`
- 공통 검사: `python -m pre_commit run --all-files --show-diff-on-failure`

## 저장소 구조

```text
yeonieum/
├── apps/
│   ├── api/            # FastAPI: 인증·권한·자료실·예산·인수인계·캘린더·AI 자료 찾기
│   └── web/            # React + TypeScript 화면
├── infra/
│   └── aws-academy/
│       ├── learner-lab/  # base.yaml · compute.yaml · activity.yaml (CloudFormation)
│       └── scaling-demo.py  # 오토 스케일링 부하 시험
├── tests/
│   ├── e2e/            # Playwright 사용자 흐름
│   └── unit/           # 규칙·스크립트 단위 테스트
├── scripts/            # Git 정책 검사
└── docs/
    ├── images/         # 구성도
    ├── presentation/   # 발표자료 PDF·대본, 시연·구조 설명 영상, 화면 캡처
    └── design/         # 기능별 설계
```

## 아직 하지 못한 것과 다음 단계

- AWS에서 학교 LLM 호출(학교 서버의 NAT IP 허용 필요, 그동안 본문 발췌로 대신)
- 경보 메일 받을 주소 등록, 학교 메일 실제 발송
- 실시간 채팅(WebSocket API)
- 공식 일정 갱신을 EC2에서 EventBridge → Lambda로 이전
- 신원 확인을 Cognito에 맡기는 방안 검토. 설계 당시 Learner Lab 안내문의 서비스 목록에 없어 앱 자체 인증으로 정했고, 랩에서 직접 확인하지는 않았습니다. Cognito를 쓰더라도 단체·역할·임기 권한은 서버가 DB에서 판단합니다.

## 문서

| 문서 | 내용 |
| --- | --- |
| [AWS Learner Lab 3계층 설계](docs/AWS_LEARNER_LAB_ARCHITECTURE.md) | 구성, 네트워크, 기능별 설계, 단계별 랩 확인 기록, 배포 절차 |
| [오토 스케일링 시연](docs/AWS_ACADEMY_SCALING_DEMO.md) | 부하 시험 절차와 판정 규칙 |
| [발표 대본](docs/presentation/yeonieum-speaker-script.md) · [발표 구성](docs/AWS_ACADEMY_PRESENTATION.md) | 슬라이드별 대본과 예상 질문, 발표 순서와 캡처 목록 |
| [실행·시연 가이드](docs/PROTOTYPE.md) | 로컬 실행, 가상 계정, 시연 순서, 검사 |
| [개발 브리프](docs/DEVELOPMENT_BRIEF.md) | 배경, 확정·미결정 사항, 기능·권한·데이터·AWS 요구 |
| [기능명세서](docs/FUNCTIONAL_SPEC.md) · [역할·권한](docs/ACCESS_CONTROL.md) · [도메인 모델](docs/DOMAIN_MODEL.md) | 기능, 권한, 개념 경계 |
| [테스트·시연 기준](docs/ACCEPTANCE.md) | 요구사항별 검증과 완료 기준 |
| [구조 안내](docs/PROJECT_STRUCTURE.md) · [기여 가이드](CONTRIBUTING.md) · [Git 협업 규칙](docs/GIT_WORKFLOW.md) | 폴더 구조, 이름 규칙, 브랜치·커밋·CI |
| [용어집](GLOSSARY.md) · [후속 개발 지침](AGENTS.md) | 도메인 용어, 이어서 작업할 때의 규칙 |
| [이전 샌드박스 배포](docs/AWS_ACADEMY_DEPLOYMENT.md) | CloudFront를 쓰던 이전 설계(Learner Lab에서는 사용 불가) |

## 운영 원칙 요약

- 기본 등록 단체는 총학생회·학과협의회·신문방송국·연합동아리·모니터링단이고, 학생성공센터 담당 선생님이 서비스 관리자입니다.
- 소속·역할·임기와 자료 소유권을 분리합니다. 임기가 끝나거나 계정이 비활성화돼도 단체의 자료·예산·감사 기록은 지우지 않습니다.
- 모든 API와 파일 링크 발급에서 서버가 조직 범위, 현재 역할·임기, 자료 상태를 매번 다시 확인합니다.
- 실제 학교 도입 일정과 승인은 아직 확정되지 않았습니다.
