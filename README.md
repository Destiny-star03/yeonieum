# 연이음

> 2026년 AWS 수업 개인 프로젝트
> 연암공과대학교 학생자치기구의 자료·예산·권한과 연도별 인수인계를 한 포털에서 관리하는 서비스.
> 임원이 바뀌어도 자료와 기록은 단체에 남습니다. AWS Academy **Learner Lab**에 3계층 구조로 배포해 오토 스케일링·메시징·복구를 실제로 확인했습니다.

### [발표자료 PDF](docs/presentation/yeonieum-slides.pdf) · [시연 영상 (1:56)](docs/presentation/demo.webm) · [구조 설명 영상 (1:57)](docs/presentation/architecture-tour.webm)

![AWS Learner Lab 3계층 구성도](docs/images/aws-learner-lab-architecture.svg)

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

## AWS 구성

Learner Lab에서 쓸 수 있는 서비스만 사용했습니다. 템플릿은 [`infra/aws-academy/learner-lab/`](infra/aws-academy/learner-lab/)에 있고, 설계와 실측 기록은 [AWS Learner Lab 3계층 설계](docs/AWS_LEARNER_LAB_ARCHITECTURE.md)에 있습니다.

| 계층 | 서비스 |
| --- | --- |
| 표현 | API Gateway HTTP API(HTTPS 입구) + VPC Link, EC2 안의 Caddy가 React 화면 제공 |
| 애플리케이션 | 내부 ALB, EC2 Auto Scaling(1~2대, 요청 수 목표 추적), FastAPI, Lambda(활동 기록) |
| 데이터 | RDS PostgreSQL(프라이빗 서브넷), DynamoDB(일정 캐시·활동 기록), S3(자료·증빙, 비공개·버전 관리) |
| 통합 | SNS → SQS(+DLQ), Outbox 패턴 |
| 운영 | CloudFormation(base·compute·activity 스택), CloudWatch 경보·대시보드, Secrets Manager, Systems Manager, NAT Gateway |

| 랩의 제약 | 택한 방법 |
| --- | --- |
| CloudFront·Cognito 없음 | API Gateway 기본 도메인으로 HTTPS 제공, 로그인은 앱이 처리 |
| IAM 역할 생성 불가 | `LabRole`·`LabInstanceProfile`과 보안 그룹끼리 연결 |
| API Gateway 요청 10 MB 한도 | 큰 파일은 서버가 권한을 확인한 뒤 S3 Presigned URL로 직접 주고받기 |
| 세션이 끝나도 과금 | 상시 스택(base)과 시연 때만 만드는 스택(compute) 분리 |
| GPU·Bedrock 없음 | 학교 LLM 서버(OpenAI 호환 API)에 요약 요청 |

## 랩에서 확인한 결과 (2026-12-15, us-east-1)

사람이 직접 늘린 인스턴스는 결과에 넣지 않았습니다. 시간은 UTC입니다.

- **오토 스케일링**: 초당 10건을 20분 보냈습니다(12,011건 성공, 실패 0). 07:15:27 상향 경보 → 07:15:33 용량 1→2(경보가 정책 실행) → 07:20 정상 서버 2대. 부하가 끝난 뒤 07:55:32 하향 경보로 2→1대.
- **폭주 차단**: 초당 80건을 3분 보내자 API Gateway가 한도(초당 50)를 넘는 요청 5,272건을 429로 돌려보냈습니다. 서버 5xx 0건, 2대 유지.
- **알림**: 자료 72개 업로드 → SNS 발행 72, 구독 2곳 전달 144(실패 0) → 알림 큐 처리 72, DLQ 0. Lambda가 DynamoDB에 활동 기록 72건을 남기고 중복 메시지는 무시했습니다.
- **큰 파일**: 10 MB 한도를 넘는 57.2 MB 자료를 S3로 직접 올리고 내려받아 SHA-256이 원본과 같았습니다. 다른 단체 계정은 링크를 받지 못했습니다(404).
- **복구 훈련**: RDS 스냅샷을 새 DB로 복원(약 6분)해 계정·자료·감사 기록 수가 같은지 확인했고, S3 버전으로 지운 파일을 되살렸습니다.

| 서버당 요청 수와 경보 | 용량과 정상 서버 수 |
| --- | --- |
| ![CloudWatch 서버당 요청 수 그래프](docs/presentation/screenshots/scaling-alarm.png) | ![CloudWatch 용량 그래프](docs/presentation/screenshots/scaling-capacity.png) |

**아직 하지 못한 것**: AWS에서 학교 LLM 호출(학교 서버 앞 Cloudflare가 차단, 그동안 본문 발췌로 대신), 경보 메일 받을 주소 등록, 학교 메일 실제 발송, 실시간 채팅(WebSocket).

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

푸시할 때마다 GitHub Actions가 다섯 작업(`api-tests`, `web-checks`, `repository-checks`, `git-policy`, `sandbox-images`)을 실행합니다.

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
    ├── presentation/   # 발표자료 PDF, 시연·구조 설명 영상, 화면 캡처
    └── design/         # 기능별 설계
```

## 문서

| 문서 | 내용 |
| --- | --- |
| [AWS Learner Lab 3계층 설계](docs/AWS_LEARNER_LAB_ARCHITECTURE.md) | 구성, 네트워크, 기능별 설계, 단계별 랩 확인 기록, 배포 절차 |
| [오토 스케일링 시연](docs/AWS_ACADEMY_SCALING_DEMO.md) | 부하 시험 절차와 판정 규칙 |
| [발표 구성](docs/AWS_ACADEMY_PRESENTATION.md) | 발표 순서와 캡처 목록 |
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
