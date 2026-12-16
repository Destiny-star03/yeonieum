# AWS Learner Lab 3계층 설계안

2026-12-10 사용자 요청: AWS Academy **Learner Lab**에서 쓸 수 있는 서비스로 연이음 인수인계 웹사이트를 구성한다. 이 문서는 요청한 항목의 가능 여부, 적용할 모범사례, 구현 순서를 정리한다. 상태는 **P(보완 제안)**이며 사용자 확정(C)이 아니다. 아래 수치와 판단은 2026-06-24판 Learner Lab 안내문과 AWS 공개 문서를 기준으로 했다. 2026-12-11~15에 사용자 승인으로 us-east-1 랩에 배포해 확인한 결과는 9절 '진행 상태'에 있다. 랩에서 직접 확인하지 않은 항목은 그렇게 표시한다.

기존 [AWS Academy 배포 절차](AWS_ACADEMY_DEPLOYMENT.md)와 [infra/aws-academy/stack.yaml](../infra/aws-academy/stack.yaml)은 Cloud Architecting 샌드박스용이며 CloudFront를 사용한다. Learner Lab에서는 이 문서의 차이점(8절)을 먼저 반영한다.

## 1. Learner Lab에서 설계를 바꾸는 제약

| 제약 | 영향 | 대응 |
| --- | --- | --- |
| 리전은 `us-east-1`, `us-west-2`만 사용 가능 | 다른 리전의 콘솔·API는 오류 | `us-east-1` 사용. `vockey`는 이 리전에만 있음 |
| **CloudFront 사용 불가**(랩에서 호출해 거부 확인). Cognito는 안내문 목록에 없었고 랩에서 직접 확인하지 않음 | 기존 스택의 CloudFront 기본 HTTPS 주소를 쓸 수 없음 | **API Gateway 기본 HTTPS 주소**로 진입. 로그인은 앱 자체 인증 유지(Cognito 위임은 후속 검토) |
| Route 53 도메인 등록 불가 | ACM 인증서를 검증할 도메인이 없어 ALB에 HTTPS를 붙이기 어려움 | ALB는 내부용(HTTP)으로 두고 외부 TLS는 API Gateway가 종료 |
| IAM 역할·사용자 생성 불가 (서비스 연결 역할은 가능) | 서비스별 최소 권한 역할을 만들 수 없음 | EC2는 `LabInstanceProfile`, Lambda·API Gateway·EventBridge는 `LabRole` 사용. 리소스 정책으로 범위를 보완 |
| EC2는 nano~large, 리전당 동시 9대·32 vCPU 이하. **20대 이상이면 계정 비활성화** | 오토스케일링 최대치를 작게 고정해야 함 | ASG 최소 1, 최대 2(시연용 3까지) |
| RDS는 nano~medium, gp2 100 GB 이하, Enhanced Monitoring 불가 | 기존 `db.t3.micro`, `MonitoringInterval: 0` 유지 | 그대로 사용 |
| Lambda 동시 실행 10개 | 채팅·큐 소비자·스케줄 함수가 10개를 공유 | SQS 이벤트 소스에 최대 동시성 2 설정, 예약 동시성은 사용하지 않음 |
| 세션 종료 시 EC2는 중지되었다가 다음 세션에 다시 시작. RDS·NAT·ALB는 계속 과금 | 예산 소진 시 계정과 자료가 삭제됨 | 상시/시연용 스택 분리(7절) |
| 랩 자격 증명은 세션마다 바뀜 | GitHub Actions에 AWS 키를 저장할 수 없음 | CI는 릴리스 묶음만 생성. 배포는 CloudShell이나 로컬에서 랩 세션으로 실행 |
| CloudTrail → CloudWatch Logs 연결 불가 | 계정 API 감사 로그를 CloudWatch로 모을 수 없음 | 앱 감사는 RDS, 활동 로그는 DynamoDB, 앱 실행 로그는 CloudWatch Logs |

## 2. 요청 항목별 판정

✅ 가능, ⚠️ 조건부(설계 변경 필요), ❌ 현 랩에서 불가.

| # | 요청 | 판정 | 모범사례 적용안 | 현재 코드 |
| --- | --- | --- | --- | --- |
| 1 | 로그인 → 해시 → RDS | ✅ | 비밀번호는 Argon2id로 저장. 세션은 불투명 토큰이며 DB에는 SHA-256만 저장. 로그인 시도 제한과 HttpOnly·Secure 쿠키 사용. 설계 당시 Cognito가 안내문 목록에 없어 자체 인증 유지(랩 미확인) | `pwdlib[argon2]` 적용, 세션 해시 저장, PostgreSQL 어댑터 있음 |
| 2 | 자료 저장 S3 | ✅ / ⚠️ | 비공개 버킷, 버전 관리, SSE, 퍼블릭 차단. **일반 자료(파일당 200 MiB)와 증빙(50 MiB)은 Presigned POST로 브라우저가 S3에 직접 업로드**하고, 서버가 크기·체크섬·형식을 검증한 뒤 READY로 전환. 다운로드는 권한 확인 후 짧은 Presigned GET | API가 `put_object`로 중계하고 EC2를 거쳐 다운로드함. API Gateway의 10 MB 한도 때문에 변경 필요(6.2) |
| 2 | 오토스케일링 | ✅ | 시작 템플릿, 두 AZ의 프라이빗 서브넷, ALB 상태 확인, `ALBRequestCountPerTarget` 목표 추적, IMDSv2, 최대 2대 | `stack.yaml`에 구현됨 |
| 2 | 로드밸런서 | ✅ | **internal ALB**. 외부 진입은 API Gateway VPC Link로만 허용. 보안 그룹 체인 VPC Link → ALB → EC2 → RDS | internal ALB 있음. 앞단이 CloudFront이므로 교체 필요 |
| 3 | 노션 캘린더 | ✅ / ⚠️ | 노션 캘린더 형태의 화면과 일정 데이터는 이미 RDS 기반으로 구현됨. 공식 일정은 EventBridge Scheduler → Lambda → DynamoDB 캐시로 갱신. **Notion Calendar 앱과의 직접 연동은 공개 API를 확인하지 못해 O로 둔다** | 캘린더 기능 있음, `dynamo_cache.py` 있음 |
| 4 | 예산 정산 | ✅ | 지출·검토·정산은 RDS 트랜잭션에서 처리. 이벤트는 Outbox에 기록한 뒤 SNS → SQS로 전파 | 예산·정산 로컬 기능 있음 |
| 4 | 실시간 채팅 → DynamoDB | ✅ | **API Gateway WebSocket API + Lambda + DynamoDB**. 접속 권한은 API가 발급하는 짧은 일회용 티켓으로 확인 | 미구현 |
| 4 | SQS / SNS | ✅ | SNS 토픽 하나에서 용도별 SQS로 분산(fan-out). 큐마다 DLQ를 두고 소비자는 멱등 처리 | 미구현 |
| 5 | JS → S3 → 배포 | ⚠️ | S3 정적 웹사이트 호스팅은 CloudFront 없이 HTTP만 지원하고 공개 버킷이 필요하므로 **사용하지 않는다**. 빌드한 JS를 **비공개 S3 릴리스 버킷**에 체크섬과 함께 올리고, 새 EC2가 내려받아 Caddy로 제공 | `package-release.sh`·`deploy.sh` 있음 |
| 6 | 권한 관리 | ✅ / ⚠️ | 앱 권한은 모든 API와 파일 URL 발급 시 서버가 소속·임기·역할·범위를 검사(기존 원칙). AWS 권한은 LabRole 공유라 최소 권한을 완전히 적용할 수 없으므로 버킷·큐 정책과 보안 그룹으로 범위를 줄인다 | 앱 RBAC 구현됨 |
| 7 | 로그 → DynamoDB | ⚠️ | 감사 원장은 업무 변경과 같은 트랜잭션에 기록해야 하므로 **RDS에 유지**한다. 조회용 활동 로그와 채팅 기록은 DynamoDB, 앱 실행 로그와 지표는 CloudWatch에 둔다 | RDS 감사 기록 있음 |
| – | 서브 VPC(서브넷) | ✅ | 전용 VPC, 2 AZ × 퍼블릭·앱·DB 3계층 서브넷, S3·DynamoDB 게이트웨이 엔드포인트 | 기존 스택은 랩 기본 VPC를 사용 |
| – | 웹 편집(간부) | ✅ / O | 간부 권한자만 공지·소개 페이지와 문서를 편집하고, 버전과 감사를 남긴다. 실시간 공동 편집은 후속 | 범위 미정 |
| – | 3-tier | ✅ | 표현: API Gateway·Caddy·React / 애플리케이션: ALB·EC2 ASG(FastAPI)·Lambda / 데이터: RDS·DynamoDB·S3 | 일부 구현 |

**HTTPS를 어디서 제공할지가 가장 큰 쟁점이다.** CloudFront와 도메인이 없으므로 `https://<id>.execute-api.us-east-1.amazonaws.com`을 공개 주소로 쓴다. ALB를 HTTP로 공개하면 비밀번호와 세션 쿠키가 평문으로 전송되므로 시연용이라도 사용하지 않는다.

## 3. 목표 아키텍처

```text
브라우저
 ├─HTTPS─ API Gateway HTTP API ($default 스테이지, 기본 도메인)          [표현 계층 진입]
 │          └─ VPC Link ─ internal ALB :8080 (앱 서브넷 2 AZ)
 │                         └─ EC2 Auto Scaling 1~2대 (t3.small, 프라이빗)  [애플리케이션 계층]
 │                              ├─ Caddy: React 정적 파일, /api 프록시
 │                              └─ FastAPI: 인증·인가·업무 API, SQS 소비 워커
 ├─WSS──── API Gateway WebSocket API ─ Lambda(connect/send/disconnect)
 └─HTTPS── S3 Presigned POST/GET (서버가 권한을 확인한 뒤 발급)

데이터 계층
 ├─ RDS PostgreSQL db.t3.micro (DB 서브넷, 앱 SG에서만 5432)  계정·역할·자료 메타·예산·감사 원장
 ├─ DynamoDB (게이트웨이 엔드포인트)  채팅 연결·메시지, 활동 로그, 공식 일정 캐시
 └─ S3 (게이트웨이 엔드포인트)  자료·증빙(비공개, 버전), 릴리스(비공개)

비동기
 FastAPI ─ Outbox ─ SNS yeonieum-events ─┬ SQS notify  → EC2 워커 → RDS 포털 알림
                                         ├ SQS activity → Lambda → DynamoDB 활동 로그
                                         └ (선택) 이메일 구독: 동의한 테스트 주소만
 EventBridge Scheduler (24h) → Lambda → 학교 학사일정·공휴일 API → DynamoDB 캐시

공통: Secrets Manager(DB·티켓 서명키·공휴일 키), CloudWatch Logs·경보, KMS 기본 암호화
```

## 4. 네트워크 설계

| 서브넷 | AZ a | AZ b | 배치 |
| --- | --- | --- | --- |
| 퍼블릭 | 10.20.0.0/24 | 10.20.1.0/24 | NAT Gateway(시연 시에만, AZ a 1개) |
| 앱(프라이빗) | 10.20.10.0/24 | 10.20.11.0/24 | internal ALB, VPC Link ENI, EC2 |
| DB(프라이빗) | 10.20.20.0/24 | 10.20.21.0/24 | RDS 서브넷 그룹 |

- VPC `10.20.0.0/16`, DNS 호스트 이름과 확인을 켠다. 앱·DB 서브넷에는 공인 IP를 할당하지 않는다.
- 보안 그룹: `vpclink-sg` → `alb-sg` 8080 → `app-sg` 8080 → `db-sg` 5432. 출처는 CIDR이 아니라 보안 그룹으로 지정한다. SSH 22는 열지 않고 Session Manager를 사용한다.
- S3·DynamoDB 게이트웨이 엔드포인트는 무료이므로 앱 라우팅 테이블에 연결한다. Amazon Linux 패키지 저장소도 S3를 통해 받는다.
- EC2가 SSM·Secrets Manager·SNS·SQS·CloudWatch Logs를 호출하려면 NAT가 필요하다. 인터페이스 엔드포인트는 서비스·AZ마다 시간당 비용이 붙어 6개 이상이면 NAT 1개보다 비싸다. 그래서 **단일 AZ NAT Gateway를 시연 스택에만 둔다**. AZ a가 장애이면 AZ b의 EC2도 외부 AWS API를 호출할 수 없다. 이는 예산 때문에 받아들인 예외이며, 운영 환경에서는 AZ마다 NAT 또는 엔드포인트를 둔다.
- Lambda는 VPC에 넣지 않는다. 채팅·로그·일정 Lambda는 DynamoDB와 외부 HTTPS만 사용하므로 NAT 없이 동작한다. RDS에 접근해야 하는 처리는 EC2 워커가 맡는다.

## 5. 계층별 서비스

| 계층 | 서비스 | Learner Lab 조건 |
| --- | --- | --- |
| 표현 | API Gateway HTTP·WebSocket API, Caddy가 제공하는 React | API Gateway는 LabRole 사용 가능. VPC Link는 서비스 연결 역할을 자동 생성(랩에서 확인) |
| 애플리케이션 | internal ALB, EC2 ASG + 시작 템플릿, FastAPI 컨테이너, Lambda | `LabInstanceProfile`, `LabRole`. 인스턴스 최대 2대 |
| 데이터 | RDS PostgreSQL, DynamoDB 온디맨드, S3 | RDS는 Burstable 등급, gp2. 백업 보존 1일 이상 |
| 통합 | SNS, SQS(+DLQ), EventBridge Scheduler | LabRole 사용 가능 |
| 운영 | CloudWatch Logs·경보, Secrets Manager, CloudFormation, Systems Manager | CloudFormation 스택을 삭제하면 자원 정리 |

## 6. 기능별 설계

### 6.1 로그인과 비밀번호

- 현재 방식(Argon2id, 세션 토큰은 해시만 저장)이 OWASP 권장안에 맞으므로 유지한다. 해시 형식과 매개변수는 해시 문자열에 함께 저장되어 있다. 매개변수를 올리면 로그인에 성공할 때 다시 해시한다.
- 로그인 실패 제한은 계정 기준과 출처 IP 기준을 함께 적용한다. API Gateway 뒤에서는 ALB가 보는 IP가 VPC Link의 IP이므로 `X-Forwarded-For`의 첫 값을 사용한다. 이 헤더는 API Gateway가 붙인 값만 신뢰한다.
- 세션 저장소가 RDS에 있으므로 EC2가 2대로 늘어나도 로그인 상태가 유지된다. ALB 고정 세션(sticky)은 필요 없다.
- DB 비밀번호는 Secrets Manager에서 생성·보관한다(`GenerateSecretString` 또는 RDS `ManageMasterUserPassword`). 기존 `NoEcho` 매개변수 입력과 Parameter Store 수동 등록 단계를 없앤다.

### 6.2 자료·증빙 S3 (변경 필요)

HTTP API의 요청·응답 본문은 10 MB, 통합 제한 시간은 30초다. 일반 자료는 파일당 200 MiB(2026-11-22 결정), 예산 증빙은 50 MiB이므로 API로 중계할 수 없다. 다음 흐름으로 바꾼다.

1. `POST /api/documents/uploads`: 서버가 연도·단체·폴더 권한을 확인하고 업로드 세션(PENDING)과 서버 지정 키 `staging/<upload-id>`를 만든다. 정확한 키와 `content-length-range`(신고한 크기와 정확히 같음, 상한은 종류별 200 MiB 또는 50 MiB) 조건을 넣은 **Presigned POST**(5분)를 반환한다.
2. 브라우저가 S3로 직접 전송한다. 버킷 CORS는 API Gateway 출처의 `POST`만 허용한다.
3. `POST /api/documents/uploads/{id}/complete`: 30초 제한 때문에 **202로 바로 응답하고 검증은 백그라운드에서** 한다. 서버가 객체를 내려받아 기존 `validate_content`와 SHA-256으로 검증한다. 통과하면 최종 키로 복사하고 버전 ID를 기록한 뒤 READY로 바꾼다. 실패하면 REJECTED로 표시하고 staging 객체를 삭제한다. 브라우저는 기존 `GET /api/documents/uploads/{id}`로 상태를 확인한다. staging 접두사에는 1일 수명 주기 규칙을 둔다.
4. 다운로드는 매 요청마다 서버가 현재 권한을 확인한 뒤 `VersionId`를 고정한 **Presigned GET**(1~5분, `response-content-disposition` 지정)으로 리다이렉트한다. URL은 만료 전까지 재사용될 수 있으므로 로그에 남기지 않는다.
5. 버킷: 퍼블릭 차단, `BucketOwnerEnforced`, SSE, 버전 관리, `aws:SecureTransport` 거부 정책. 삭제 보호를 위해 `DeletionPolicy: Retain`을 유지한다.

10 MB보다 작은 파일만 시연한다면 현재 방식으로도 동작한다. 다만 200 MiB·50 MiB 요구를 만족하지 못하므로 위 변경을 우선한다. 현재 코드 상태와 구현 범위는 9절 3단계 검토를 따른다.

### 6.3 오토스케일링·로드밸런서

- 기존 템플릿의 시작 템플릿, IMDSv2, 암호화 EBS, ELB 상태 확인, `ALBRequestCountPerTarget` 목표 120 정책을 유지한다. 시연 절차는 [오토 스케일링 시연](AWS_ACADEMY_SCALING_DEMO.md)을 따르되, 부하 대상 주소를 API Gateway 주소로 바꾼다. HTTP API 기본 스로틀(계정 10,000 rps)은 시연 부하보다 훨씬 크다.
- 상태 없는 앱 서버 원칙: 세션은 RDS, 파일은 S3, 채팅은 DynamoDB에 둔다. EC2 로컬 디스크에는 임시 파일만 둔다.
- 롤링 배포는 원래 Instance Refresh로 계획했다. 하지만 Learner Lab SCP가 이를 거부하므로, 용량을 2로 늘렸다가 이전 EC2를 빼는 방식으로 교체한다(12절). 최대 2대이므로 교체 중에도 9대 제한을 넘지 않는다.

### 6.4 캘린더와 공식 일정

- 사용자 일정은 RDS에 유지한다. 반복·참여자·권한 규칙은 [CALENDAR.md](design/CALENDAR.md)를 따른다.
- 공식 일정 갱신을 API 프로세스에서 분리한다. EventBridge Scheduler(`rate(24 hours)`, LabRole)가 Lambda를 실행하고, Lambda는 학교 학사일정과 한국천문연구원 공휴일 API를 호출해 기존 `DynamoCalendarCache` 형식으로 저장한다. 갱신에 실패하면 이전 자료를 보존하는 규칙([EXTERNAL_CALENDARS.md](design/EXTERNAL_CALENDARS.md))을 그대로 따른다. EC2는 `YEONIEUM_EXTERNAL_SYNC=0`으로 두고 캐시만 읽는다.
- 공휴일 인증키는 Secrets Manager에 두고 Lambda만 읽는다. 키가 없으면 지금처럼 연결 대기를 표시한다.
- **Notion Calendar 연동(O-14 제안)**: Notion Calendar 앱에서 쓸 수 있는 공식 쓰기 API를 확인하지 못했다. 필요하면 권한 범위의 일정을 서명 토큰 URL의 ICS 구독(읽기 전용)으로 내보내는 방안을 검토한다. 이 방안은 토큰이 유출되면 일정이 노출되므로 별도 결정이 필요하다.

### 6.5 예산 정산과 SNS·SQS

- 지출 등록·검토·초과 확인·전체 정산은 지금처럼 RDS 트랜잭션에서 처리하고 잔액 규칙(DM-C03·C04)을 유지한다. 메시지 큐가 금액 계산이나 승인을 대신하지 않는다.
- **Transactional Outbox**: 업무 변경과 같은 트랜잭션에 `outbox_events(id, type, payload, created_at, published_at)`를 기록한다. 커밋한 뒤 발행기가 SNS로 보내고 `published_at`을 채운다. 발행에 실패하면 다음 주기에 다시 보낸다. 이렇게 하면 커밋과 발행이 어긋나 알림이 빠지거나 유령 이벤트가 생기는 문제를 막는다.
- SNS `yeonieum-events` → SQS `notify`, `activity`. 각 큐는 DLQ(`maxReceiveCount` 5)를 두고, 가시성 제한 시간은 처리 시간의 6배로 잡는다. 표준 큐는 중복·순서 역전이 생길 수 있으므로 소비자는 이벤트 ID로 멱등 처리한다.
- `notify` 소비자는 EC2의 FastAPI 워커(롱 폴링)이며 RDS에 포털 알림을 만든다. `activity` 소비자는 Lambda(최대 동시성 2)이며 DynamoDB에 기록한다.
- 메시지에는 ID와 종류만 넣고 영수증 내용·금액 상세 같은 민감 정보는 넣지 않는다. 소비자가 권한 범위 안에서 DB를 다시 조회한다.
- SNS 이메일 구독은 실제 주소의 수신 확인이 필요하다. 동의한 팀원의 테스트 주소에만 사용하고, 학교 실주소로 발송했다고 보고하지 않는다.

### 6.6 실시간 채팅

| 테이블 | 키 | 속성·설정 |
| --- | --- | --- |
| `chat-connections` | PK `connection_id` | `user_id`, `rooms`(허용 방 목록), `expires_at`(TTL). GSI `user_id` |
| `chat-messages` | PK `room_id`, SK `sent_at#message_id` | `sender_id`, `body`(4 KB 이하), 보존 기간은 O-08 |
| `chat-tickets` | PK `jti` | TTL 60초. 조건부 삭제로 1회 사용 보장 |

1. 브라우저가 `POST /api/chat/tickets`를 호출하면 FastAPI가 현재 소속·역할로 입장 가능한 방을 계산한다. 그 결과로 60초짜리 HMAC 서명 티켓(서명키는 Secrets Manager)을 발급하고 `jti`를 저장한다.
2. `wss://...?ticket=`로 연결하면 `$connect`의 Lambda 권한 부여자가 서명·만료·`jti` 1회 사용을 검사한다. 쿠키는 다른 도메인이라 전달되지 않으므로 티켓 방식을 쓴다. 쿼리 문자열이 로그에 남을 수 있어 수명을 짧게 두고 한 번만 쓸 수 있게 한다.
3. `sendMessage` Lambda는 연결의 `rooms`에 해당 방이 있는지 확인하고 저장한 뒤, 같은 방의 연결에 `@connections`로 전송한다. 끊긴 연결(410)은 정리한다.
4. 역할이 회수되면 Outbox 이벤트가 발생하고, 해당 사용자의 연결을 끊는다. API Gateway의 연결 최대 2시간, 유휴 10분 제한 때문에 재연결할 때마다 권한을 다시 계산한다.
5. 과거 메시지 조회는 WebSocket이 아니라 FastAPI REST에서 매번 권한을 확인한 뒤 DynamoDB를 조회한다.

방 단위(단체·하위 조직·간부진)와 공유 대상 규칙은 [ACADEMIC_SCOPES.md](design/ACADEMIC_SCOPES.md)의 그룹 정책을 재사용한다. 선생님이 모든 채팅을 자동으로 열람하는 기능은 만들지 않는다(O-01).

### 6.7 프런트엔드 빌드와 배포

1. CI가 `npm run build`와 Docker 이미지를 만든다. `package-release.sh`가 체크섬과 릴리스 ID를 생성한다.
2. 운영자가 랩 세션의 CloudShell이나 로컬에서 비공개 릴리스 버킷 `releases/<id>/`에 업로드한다.
3. CloudFormation 매개변수 `ReleaseId`와 체크섬을 바꾸고 EC2를 교체한다(12절. Learner Lab에서는 Instance Refresh가 거부된다). EC2는 SHA-256을 확인한 뒤에만 실행한다(기존 `deploy.sh`).
4. 롤백은 이전 릴리스 ID로 같은 절차를 반복한다. 릴리스 객체는 최소 직전 2개를 보존한다.

CodeDeploy도 사용할 수 있지만, 현재 불변 릴리스와 EC2 교체 방식이 더 단순하므로 추가하지 않는다.

### 6.8 권한 관리

- **앱 권한(필수)**: 서버가 모든 API·파일 URL·채팅 티켓 발급 때 조직 범위, 현재 소속·임기, 역할, 자료 상태를 검사한다. 화면 숨김이나 오래된 토큰 정보만으로 인가하지 않는다([ACCESS_CONTROL.md](ACCESS_CONTROL.md)).
- **AWS 권한(랩 제약)**: 모든 컴퓨팅이 LabRole을 공유하므로 IAM 최소 권한을 완전히 적용할 수 없다. 다음으로 보완한다.
  - S3 버킷 정책: TLS 강제, 퍼블릭 차단. 가능하면 VPC 엔드포인트 조건(`aws:SourceVpce`)을 적용한다. 단, Presigned URL은 브라우저가 쓰므로 해당 접두사는 예외로 한다.
  - SQS 정책: 해당 SNS 토픽에서만 `SendMessage`를 허용한다.
  - 보안 그룹 체인과 프라이빗 서브넷, 공개 RDS 금지.
  - compute 스택의 EC2는 부팅할 때 마스터 비밀로 `yeonieum_app` 역할을 만들거나 비밀번호를 맞춘다. `LabInstanceProfile`은 원래 랩의 모든 비밀을 읽을 수 있으므로 이 방식으로 권한이 늘지는 않는다. 비밀은 root 전용 임시 파일에만 두고 출력하지 않는다. 운영 계정에서는 일회성 마이그레이션 역할로 분리한다.
  - 실제 운영 계정에서는 서비스별 역할을 분리한다는 것을 문서와 발표에 함께 밝힌다.

### 6.9 로그

| 종류 | 저장소 | 이유 |
| --- | --- | --- |
| 감사 원장(권한 부여·회수, 정산 확정, 삭제·복원) | RDS (현행) | 업무 변경과 같은 트랜잭션이어야 누락·위조가 생기지 않는다 |
| 사용자 활동 로그(조회·업로드·로그인 성공/실패) | DynamoDB `activity-log` PK `org_id#YYYY-MM`, SK `at#event_id`, GSI `actor_id` | 요청한 DynamoDB 로그. 쓰기가 많고 기간 단위로 조회하는 패턴에 맞는다 |
| 앱 실행 로그·오류 | CloudWatch Logs(Docker `awslogs` 드라이버, 보존 14일) | 경보와 검색. 비밀번호·토큰·Presigned URL·영수증 내용은 기록하지 않는다 |
| 지표·경보 | CloudWatch | ALB 5xx, 대상 비정상, RDS CPU·여유 저장 공간, DLQ 메시지 수 1 이상 |

활동 로그의 보존 기간과 TTL은 개인정보 정책(O-08)에서 정한다. 정하기 전에는 TTL을 걸지 않고 랩 종료 전에 내보낸다.

### 6.10 웹 편집(간부)

O-15 제안: 단체 소개·공지 페이지와 인수인계 문서를 간부가 웹에서 편집하는 기능. 편집 권한은 역할 카탈로그의 명시적 권한으로 부여하고, 직책 이름만으로 자동 부여하지 않는다. 저장할 때마다 버전과 감사를 남기고 동시 편집 충돌은 버전 번호로 거절한다. 실시간 공동 편집은 6.6의 WebSocket 기반을 재사용하는 후속 범위다. 대상 페이지와 권한자는 사용자 결정이 필요하다.

### 6.11 AI 안내 (RAG, 하이브리드 A안)

> **2026-12-13 갱신**: 사용자 결정 C-42로 질의응답 대신 ‘AI 자료 찾기’(자료가 있는지 + 내용 요약)를 구현했다. 요약 모델은 C-43에 따라 학교 LLM 서버(`yc-gemma-4-26b-a4b`, OpenAI 호환)이고, AWS에서는 EC2가 학교 서버를 직접 부른다. 그래서 아래의 팀 PC 작업기·SQS 구성은 쓰지 않는다(한때 로컬 구현했으나 사용자 요청으로 지움, 커밋 fbde6b7). 키는 Secrets Manager → `/run/secrets/ai-api-key`로 전달할 계획이며 템플릿 변경과 랩 확인은 승인 후다. 현재 설명은 [AI 자료 찾기](design/KNOWLEDGE.md#aws에서)가 우선한다.

2026-12-11 사용자 결정(C-26): 웹·인증·권한 계산·근거 검색은 AWS에서 하고, Gemma 4 답변 생성은 팀 PC(RTX 4060 Ti 8 GB)의 Ollama가 맡는다. AI 지식 자료의 포함 승인은 담당 선생님이 한다. 이렇게 나누는 이유는 랩 조회 결과 때문이다. Bedrock은 목록 조회부터 거부되고, EC2는 large 이하만 허용되어 GPU를 쓸 수 없다. 아래 질의응답 설계는 P이며 아직 구현하지 않았다. 같은 구성 요소를 쓰는 **AI 문서 작성(C-28)**은 2026-12-11 로컬에 먼저 구현했다(양식 RAG + 로컬 Ollama 작업기, 테스트는 가짜 모델). AWS에서는 꺼져 있으며, 작업 테이블의 대기 건을 SQS `assistant-jobs`로 보내고 PC 작업기가 가져가는 방식으로 옮긴다.

```text
브라우저 ─POST /api/assistant/questions─▶ FastAPI(EC2)
   1. 현재 소속·역할·임기로 열람 범위 계산 (자료 목록과 같은 규칙)
   2. 범위 안의 승인·유효 지식 조각만 검색 (RDS, SQL에서 범위 필터)
   3. SQS assistant-jobs에 {job_id, 질문, 근거 조각} 전송 → 202 {job_id}
팀 PC 작업기 ─롱 폴링(아웃바운드만)─▶ SQS
   4. Ollama gemma4(E4B 우선, 12B 비교)로 근거 기반 답변·인용 생성
   5. DynamoDB assistant-results에 상태·답변·인용 저장 (TTL 1일)
브라우저 ─GET /api/assistant/questions/{id}─▶ FastAPI
   6. 작업 소유자를 확인하고, 인용 자료가 지금도 열람 범위·승인 상태인지 다시 확인한 뒤 반환
```

- **지식 자료**: 일반 자료 가운데 담당 선생님이 승인했고 유효기간 안인 버전만 쓴다. 승인·취소·만료는 감사에 남긴다. 증빙, 개별 지출, 개인정보 자료는 승인하더라도 제외한다(C-22). 새 버전이 올라오거나, 자료가 삭제되거나, 승인이 취소되면 해당 조각을 검색 대상에서 뺀다.
- **색인**: PDF·DOCX·HWP(기존 변환기)에서 텍스트를 추출한다. 문단 단위 조각에 자료 ID, 버전, 단체·공유 범위, 학년도를 붙인다. 저장소는 RDS PostgreSQL의 `pgvector`와 `pg_trgm`이다. AWS 문서에는 RDS PostgreSQL 17이 pgvector를 지원한다고 되어 있지만, 스택을 만든 뒤 실제로 확인해야 한다. 확장은 compute 부팅 SQL에서 만든다.
- **작업 메시지**: 사용자 ID와 개인정보는 넣지 않고 질문과 근거 조각만 보낸다. 근거 조각은 이미 권한 필터를 통과한 것이다. 문서 본문의 지시문은 데이터로만 다룬다.
- **장애 처리**: 작업기가 꺼져 있거나 60초 안에 답하지 못하면 FAILED로 표시하고 자료실 검색을 안내한다(X-06). 다섯 번 실패한 메시지는 DLQ로 보낸다.
- **PC 작업기 보안**: 인바운드 포트를 열지 않는다. 랩 자격 증명은 세션마다 PC의 `~/.aws/credentials`에 새로 넣는다. Ollama는 `127.0.0.1`에서만 열어 둔다.
- **검증**: X-06 기준을 따른다. 질문 20개 중 18개 이상 근거 있는 정답이어야 하고, 권한 밖 노출이나 허위 답변은 한 건이라도 있으면 실패다. 승인 취소가 다음 질문부터 반영되는지도 확인한다. 개발은 로컬에서 먼저 하고(작업기와 같은 PC), 이후 SQS로 분리한다.
- **인프라 반영 시점**: 앱 코드가 생긴 뒤 base 스택 업데이트로 SQS `assistant-jobs`와 DLQ, DynamoDB `assistant-results`를 추가한다. 둘 다 새 자원을 더하는 업데이트라 기존 RDS·S3를 교체하지 않는다. 미결정은 O-16(임베딩 위치)이다.

## 7. 비용과 구동 시간

`us-east-1` 온디맨드 기준 대략적인 값이다. 실제 금액은 [AWS Pricing Calculator](https://calculator.aws/)와 랩 예산 표시로 확인한다. 랩 예산 갱신은 8~12시간 늦게 반영된다.

| 자원 | 시간당 약 | 30일 상시 약 |
| --- | --- | --- |
| ALB | $0.0225 + LCU | $17~22 |
| EC2 t3.small 1대 | $0.021 | $15 |
| RDS db.t3.micro PostgreSQL + gp2 20 GB | $0.018 + 저장소 | $13 + $2.3 |
| NAT Gateway 1개 | $0.045 + GB당 $0.045 | $33 |
| 퍼블릭 IPv4(NAT EIP) | $0.005 | $3.6 |
| Secrets Manager 비밀 3개 | – | $1.2 |
| API Gateway·Lambda·DynamoDB·SQS·SNS·S3 | 시연 규모에서 요청당 과금 | 1달러 내외 |

모두 상시로 켜 두면 월 약 $85로 일반적인 Learner Lab 예산을 빠르게 소진한다. 그래서 CloudFormation 스택을 두 개로 나눈다.

- **`yeonieum-base` (상시 유지)**: VPC·서브넷·게이트웨이 엔드포인트, S3, DynamoDB, Secrets Manager, RDS, SNS·SQS, Lambda, EventBridge, API Gateway HTTP·WebSocket API와 `$default` 스테이지. API ID가 유지되므로 공개 주소가 바뀌지 않는다.
- **`yeonieum-compute` (시연 때만)**: NAT Gateway·EIP, internal ALB, VPC Link·통합·`$default` 경로, 시작 템플릿, ASG·스케일링 정책.

작업 종료 순서: `yeonieum-compute` 삭제 → RDS 중지 → 랩 종료. 재시작 순서: RDS 시작 → `yeonieum-compute` 생성 → 상태 확인. RDS는 7일 뒤 자동으로 다시 시작되므로 일정을 기록한다. 시연 40시간/월 기준으로는 RDS 저장소와 소액 서비스를 포함해 월 $10~15 수준으로 예상한다(검증 전 추정).

## 8. 기존 `infra/aws-academy/stack.yaml`과의 차이

아래 변경은 [learner-lab/base.yaml](../infra/aws-academy/learner-lab/base.yaml)과 [learner-lab/compute.yaml](../infra/aws-academy/learner-lab/compute.yaml)에 반영했다. 2026-12-10에 작성하고 2026-12-11에 첫 배포 흐름을 보완했다. cfn-lint와 로컬 리허설을 거쳐 2026-12-11에 랩에서 생성했다(9절 진행 상태). 단, WebSocket API·Lambda·EventBridge Scheduler는 앱 코드가 생긴 뒤(9절 5·6단계) 추가한다. 기존 `stack.yaml`은 Cloud Architecting 샌드박스용으로 남겨 둔다.

| 기존 | Learner Lab 변경 |
| --- | --- |
| CloudFront VPC Origin + Distribution, CloudFront 프리픽스 목록 SG | API Gateway HTTP API + VPC Link, `vpclink-sg` 출처 SG |
| 기존 랩 VPC·서브넷을 매개변수로 받음 | 전용 VPC·3계층 서브넷을 `base` 스택에서 생성 |
| `ExistingInstanceProfile` 입력 | 기본값 `LabInstanceProfile` |
| `DbMasterPassword` NoEcho + Parameter Store 수동 등록 | Secrets Manager 생성·참조 |
| `YEONIEUM_PUBLIC_ORIGIN=https://<cloudfront>` | `https://<api-id>.execute-api.us-east-1.amazonaws.com`. Caddy가 `Host`를 이 값으로 바꾸므로 API의 TrustedHost 검사는 그대로 동작 |
| 단일 스택 | `base` / `compute` 분리 |
| 없음 | DynamoDB 채팅·활동 로그 테이블, SNS·SQS·DLQ, WebSocket API, Lambda 4종, EventBridge Scheduler |

## 9. 구현 순서와 완료 기준

| 단계 | 내용 | 완료 기준(실제 확인한 것만 완료로 보고) |
| --- | --- | --- |
| 0 | 랩 확인 (10절 명령) | 서비스 연결 역할·LabRole·리전·예산 확인 기록 |
| 1 | `base` 스택: VPC, S3, DynamoDB, Secrets, RDS | RDS가 퍼블릭이 아니고, 버킷 퍼블릭 차단 상태 확인 |
| 2 | `compute` 스택: NAT, ALB, ASG, API Gateway VPC Link | `https://<api>/api/health`가 `database: postgresql` 반환. 대상 정상 1대 |
| 3 | S3 Presigned 업로드·다운로드 전환 | 49 MiB 업로드 성공, 51 MiB 거절, 권한 없는 사용자 403, 형식 위조 REJECTED. API·E2E 테스트 |
| 4 | Outbox + SNS·SQS + 포털 알림 + 활동 로그 | 중복 메시지 주입 시 알림 1건, DLQ 경보 동작 |
| 5 | 채팅 WebSocket | 권한 없는 방 전송 거절, 티켓 재사용 거절, 역할 회수 후 연결 종료 |
| 6 | EventBridge 공식 일정 Lambda | 실패 시 이전 캐시 유지 확인. 공휴일 키는 실제 호출 성공 시에만 완료 |
| 7 | 오토스케일링 시연 | 경보 → 활동 성공 → 정상 대상 2대 화면 캡처 |
| 8 | 백업·복구 | RDS 스냅샷 복원과 S3 버전 복원을 1회 수행하고 결과 기록 |
| 9 | AI 안내 (6.11, C-26) | 로컬에서 권한 필터 검색과 Gemma 4 답변. 이후 SQS 작업기 분리. X-06 20문항 기준 통과, 권한 밖 노출 0 |

테스트는 기존처럼 외부 통신을 끄고 실행한다. AWS 통합은 moto 같은 모의 검사와 실제 랩 검증을 구분해서 보고한다.

### 진행 상태 (2026-12-11)

| 단계 | 상태 | 근거 |
| --- | --- | --- |
| 0~2 | **랩에서 확인(2026-12-11, us-east-1)** | 0단계 조회 결과: CloudFront 거부, LabRole·`AWSServiceRoleForAPIGateway` 있음, PostgreSQL 17.12 사용 가능. base는 1차 생성에 실패했고 수정 후 04:19 UTC에 완료했다(아래 기록). compute는 04:22 UTC에 완료했다. 실제로 생성된 자원은 VPC Link, 접근 로그, 대시보드다. 04:26 UTC에 HTTPS `/api/health`가 `{"status":"ok","mode":"sandbox","database":"postgresql"}`를 반환했다. ALB 대상 1대 `healthy`, 출처 없는 POST 403을 확인했다. RDS는 공개되지 않았고 암호화되어 있으며, 버킷 2개는 퍼블릭 차단 상태다. |
| 3 | **구현·랩 확인(2026-12-15)** | 아래 "3단계 구현". 업로드는 Presigned POST(정확한 크기, 5분), 8 MiB 넘는 다운로드는 권한 확인 뒤 서명된 S3 링크(2분)로 303. 서버 검증 단계는 30초 안에 끝나는 동기 처리다. 예산 증빙(multipart)은 아직 API 경유다. |
| 4 | **자료 알림 + 활동 로그 소비자. 랩 확인(2026-12-15)** | 2026-12-11 C-27. 아래 "4단계 구현"과 "4단계 랩 확인" 참고. 활동 로그 소비자는 별도 스택 `activity.yaml`(Lambda)이다. 일정 알림의 큐 전환은 후속이다. |
| 5 | 미착수 | WebSocket API·Lambda 템플릿과 앱 코드가 없다. DynamoDB 채팅 테이블만 있다. **후속** |
| 6 | **임시: EC2가 갱신(랩 확인)** | 2026-12-11 사용자 선택(1번). compute의 `YEONIEUM_EXTERNAL_SYNC=1`로 EC2가 1시간마다 학교 학사일정을 가져와 DynamoDB 캐시에 쓴다. 09:58 UTC에 `school#2026`에 53건이 저장된 것을 확인했다. 이전에는 갱신 주체가 없어 캐시가 0건이었다. 공휴일은 인증키가 없어 연결 대기 상태다. 설계대로 EventBridge → Lambda로 옮기는 일은 **후속**이다. |
| 7 | **랩 실측(2026-12-15)** | [오토 스케일링 시연](AWS_ACADEMY_SCALING_DEMO.md) 절차대로 `scaling-demo.py`로 초당 10건을 20분(12,011건 성공, 실패 0) 보냈다. 07:15:27 UTC 상향 경보 → 07:15:33 원하는 용량 1→2(원인: 경보가 정책 실행, 수동 변경 없음) → 07:17:39 EC2 실행 → 07:20 정상 대상 2대. 이후 대상당 300건/분으로 경보가 유지됐지만 최대 2대에서 멈췄다. 경보 판단 3분(07:12~07:14) 중 앞 2분은 자료 업로드·열람 확인 요청이었다(부하 시작 07:14:22). 이어서 임시 스크립트로 초당 80건을 3분 보내 API Gateway 스테이지 한도(50/s, 버스트 100)를 확인했다: API Gateway 4xx(429) 5,272건, 대상 5xx 0, CPU 최대 3%. 부하 종료(07:37:36) 뒤 07:55:32에 하향 경보가 정책을 실행해 2→1대로 줄었다(07:56:32 완료). 증거는 Git 제외 `local-data/scaling-evidence-20261215/`(summary.md, evidence.json, 분별 CSV, CloudWatch 그래프)와 `local-data/scaling-capture-20261215/load.log`. 콘솔 화면 캡처는 별도로 남긴다. |
| 8 | **1회 수행(2026-12-15)** | 아래 "8단계 훈련 기록". |
| 9 | 결정 완료(C-26), 미구현 | 6.11 |

**0~2단계에서 로컬로 확인한 항목**

- PostgreSQL 17 컨테이너에서 앱 DB 역할 SQL을 실행했다. 슈퍼유저가 아닌 `CREATEROLE` 마스터 계정으로 실행했고, 동시 2회와 반복 실행, 비밀번호 교체 후 이전 비밀번호 거부, 앱 역할의 테이블 생성을 확인했다.
- 렌더링한 UserData의 bash 문법과 대시보드 JSON을 확인했다.
- 로컬에서 릴리스 이미지를 패키징하고 Caddy 설정을 검증했다.
- 같은 이미지로 sandbox 컨테이너를 실행했다. Caddy를 거친 `/api/health` 응답, 출처 없는 POST 403, 관리자 생성 모듈 import를 확인했다.
- `scaling-demo.py`로 로컬 1분 부하를 보내 240건 모두 HTTP 200을 받았다.

**4단계 구현: 자료 알림 Outbox → SNS → SQS (2026-12-11)**

- **기록**: 자료 업로드 완료(`version:N`)와 공유 범위 변경(`share:N`) 때, 자료 변경과 같은 트랜잭션에 `outbox_events`(종류, 내용, 기록·발행·처리 시각)를 쓴다. 내용에는 그 시점의 자료 행과 변경 전 행이 들어간다. 큐가 늦게 처리해도 기록 시점의 상태로 수신자를 정하기 위해서다. 코드: `apps/api/src/yeonieum/core/outbox.py`, `modules/notifications/service.py`
- **로컬**: 토픽과 큐가 설정되지 않았으면 같은 트랜잭션 안에서 처리기를 바로 실행한다. 결과는 이전 동작과 같다.
- **AWS(sandbox)**: `YEONIEUM_EVENTS_TOPIC_ARN`과 `YEONIEUM_NOTIFY_QUEUE_URL`이 모두 있으면 큐 모드가 된다. 하나만 있으면 시작하지 않는다. 각 API 인스턴스에서 두 스레드가 돈다.
  - **발행기**(1초 주기): 커밋된 미발행 이벤트를 `FOR UPDATE SKIP LOCKED`로 가져와 SNS에 보낸다. 그래서 EC2가 2대여도 이벤트마다 메시지는 하나다.
  - **소비자**(20초 롱 폴링): SQS 메시지를 받아 처리한 뒤에만 삭제한다.
- **메시지**: `{"event_id", "kind"}`만 보낸다. 자료 제목과 공유 설정은 RDS 밖으로 나가지 않는다.
- **실패 처리**:
  - 발행에 실패하면 다음 주기에 다시 보낸다.
  - 처리에 실패하거나 형식이 잘못된 메시지는 삭제하지 않는다. 다섯 번 받으면 DLQ로 옮겨지고 `NotifyDeadLetterAlarm`이 울린다.
  - 같은 메시지가 두 번 와도 알림 테이블의 고유 제약 때문에 알림은 1건이다.
- **정리**: 처리 후 7일이 지난 이벤트는 삭제한다.
- **compute 템플릿**: base 출력 `EventsTopic`·`NotifyQueueUrl`을 환경 변수로 넘긴다. 이 변경을 반영하려면 compute 스택 업데이트와 Instance Refresh가 필요하다. 이전 compute로 새 릴리스를 띄우면 로컬 방식으로 동작한다.
- **로컬 검증**:
  - `apps/api/tests/test_outbox.py`(가짜 SNS·SQS)로 다음을 확인했다. 큐 전달 전에는 알림이 없다. 메시지에 제목이 없다. 중복 전달에도 알림은 1건이다. 잘못된 메시지와 처리 실패는 삭제하지 않는다. 발행 실패 후 다시 보낸다. 백그라운드 스레드로 자동 전달된다. 환경 변수 검증이 동작한다.
  - PostgreSQL 17.12에서 동시 발행 2개가 각 이벤트를 한 번씩만 보냈다.
  - API 테스트 215개가 통과했다.
- **랩에서 확인할 것**:
  - LabInstanceProfile의 `sns:Publish`·`sqs:ReceiveMessage` 허용
  - NAT를 통한 SNS·SQS 호출
  - 계정 2개로 업로드한 뒤 30초 안에 알림이 오는지
  - SQS 콘솔의 메시지 수 지표
- **아직 아닌 것**: 브라우저에는 여전히 30초마다 확인하는 방식으로 보인다. 즉시 전송은 5단계(WebSocket)다.
- **랩 배포(2026-12-11)**:
  - 릴리스 `94433fb8…`로 compute를 업데이트했다(09:45 UTC). Instance Refresh는 SCP가 거부해서 최소·원하는 용량을 잠시 2로 올리는 방식으로 교체했다. 새 EC2는 09:58:42에 healthy가 됐고, 이전 EC2는 09:58:53에 제거했다.
  - 컨테이너에 토픽·큐 환경 변수가 들어간 것을 확인했다.
  - 소비자 롱 폴링이 동작하는 것을 확인했다. 09:54~09:59 구간의 `NumberOfEmptyReceives`가 2였다.
  - SNS 발행과 알림 생성은 실제 업로드로 확인해야 한다.

**4단계 랩 확인 (2026-12-15, us-east-1)**

- **SNS 발행**: 가상 담당 선생님 계정으로 학과협의회·총학생회에 자료 72개를 올렸다(07:09~07:12 UTC). 07:00 이후 SNS `NumberOfMessagesPublished` 72, 구독 2곳 `NumberOfNotificationsDelivered` 144, 실패 0.
- **알림 큐**: Notify 큐 받음 72 → 꺼냄 72 → 삭제 72, DLQ 0. 앱에서 가상 학회장(학과협의회)·가상 학생회장(총학생회)에게 알림 각 36건, 다른 단체의 가상 국장(신문방송국)에게 0건.
- **활동 로그 소비자 추가**: [activity.yaml](../infra/aws-academy/learner-lab/activity.yaml)로 `yeonieum-activity` 스택을 만들었다(LabRole, Python 3.12, 배치 10, 최대 동시성 2, 부분 실패 보고). 소비자가 없어 쌓여 있던 72건을 처리해 DynamoDB `ActivityLog`에 72건(`kind#document.notify`)을 기록했고 큐·DLQ는 0이다. 이미 처리한 이벤트를 다시 보내자 `{"written": 0, "duplicates": 1}`로 한 번만 기록됐다(처리 표시와 기록을 한 트랜잭션으로 쓴다). DLQ 경보와 Lambda 오류 경보를 둔다.
- **기록 내용**: 메시지가 `event_id`·`kind`만 담으므로 활동 기록도 이벤트 ID·종류·발행·기록 시각뿐이다. 단체·행위자 ID를 메시지에 더하면(제목 등은 계속 제외) 소비자는 `org#<단체>` 키와 `actor_id`로 기록한다. 이 확장과 화면 조회는 새 릴리스가 필요해 후속이다.
- **검증**: `tests/unit/test_activity_consumer.py`가 템플릿에 들어 있는 코드를 그대로 실행해 원문·SNS 봉투 메시지, 중복, 잘못된 메시지·일시 실패의 재시도를 확인한다. cfn-lint 1.61.0 통과.

**3단계 구현 (2026-12-15)**

- 코드: `modules/documents/storage.py`(`direct_upload`, `open_staged`, `drop_staged`, `download_url`), `router.py`(`POST /api/documents/uploads/{id}/complete`, 대기 중 세션 조회 시 새 양식), 웹 `features/documents/api.ts`. 로컬 모드는 기존 PUT 경로 그대로다.
- 흐름: 세션 등록 → S3 `staging/<id>`로 브라우저가 직접 POST(204) → `complete`에서 서버가 크기·SHA-256·형식을 다시 확인하고 `documents/<key>`로 올린 뒤 READY. 실패하면 REJECTED, staging은 지우고(남으면 1일 수명 규칙) 자료는 등록하지 않는다.
- 테스트: `apps/api/tests/test_direct_transfer.py`(가짜 S3) 5개, API 전체 250개 통과, E2E 17개(자료실·카드·인수인계·AI) 통과.
- 랩 확인: 릴리스 `feca78bf…`(로컬 빌드, 미커밋 변경 포함)로 compute를 업데이트하고 EC2를 교체했다(사람이 한 교체, 결과로 세지 않음). 10 MB 제한에 막혔던 57.2 MB·26.8 MB 발표 자료 3개를 두 단체에 올렸다(S3 POST 204, 완료 READY). 자기 단체 계정은 303 → S3 200, 원본과 SHA-256 일치, `attachment` 헤더. 다른 단체 계정은 404로 링크가 발급되지 않았다. S3 CORS 사전 요청도 API 출처로 허용됐다.

**8단계 훈련 기록 (2026-12-15)**

- RDS: 수동 스냅샷(08:12 UTC) → 같은 DB 서브넷 그룹·보안 그룹·비공개로 복원(약 6분) → EC2에서 Session Manager로 두 DB를 조회했다. 계정 6 · 자료 73 · 버전 73 · 폴더 28 · 감사 136으로 같았다. 복원한 DB와 수동 스냅샷은 삭제했다.
- S3: 자료 버킷 `drill/`에 v1·v2를 올리고 삭제(삭제 표시) → 조회 404 → v1 버전을 copy-object로 현재 버전으로 되살림 → SHA-256 일치. 훈련 객체의 모든 버전과 삭제 표시를 지웠다.

**경보 알림 (2026-12-15)**: base에 `AlertTopic`(SNS)과 선택 매개변수 `AlertEmail`(메일 구독, 수신 확인 필요)을 두고 base·compute·activity의 경보 5개(알림·활동 DLQ, 활동 Lambda 오류, 정상 대상 0, 대상 5xx 10건/5분 신규)를 연결했다. 변경 세트로 RDS·S3 변경이 없음을 확인한 뒤 적용했다. 메일 주소는 아직 받지 않았다.

**학교 LLM 키 (2026-12-15)**: Secrets Manager `yeonieum/ai-api-key`를 compute `AiKeySecret`으로 넘겨 EC2가 `/etc/yeonieum/ai-api-key`(10001, 0400)로 쓰고 컨테이너에 읽기 전용으로 붙인다. 앱은 키를 읽었지만(`mode: api`) **학교 서버 앞 Cloudflare가 AWS(IAD)에서 온 요청을 봇 확인으로 403 처리**한다(`cf-mitigated: challenge`, 한국 PC에서는 401). 학교 서버 관리자가 NAT 공인 IP를 허용해야 하며, NAT는 compute를 새로 만들 때마다 IP가 바뀌므로 허용을 받으면 EIP를 base로 옮긴다. 그전까지 AWS의 AI 자료 찾기는 본문 발췌로 동작한다.

**3단계 검토: S3 직접 업로드·다운로드 (구현 전 설계 기록)**

- 현재 일반 자료는 2단계로 올린다.
  1. `POST /api/documents/uploads`로 크기·SHA-256·메타데이터를 등록한다(PENDING, 30분).
  2. `PUT …/uploads/{id}/content`로 본문을 API에 스트리밍한다.
  3. 서버가 크기·해시·형식을 검증한 뒤 `FileStore.publish`가 `put_object`로 올린다.
- 예산 증빙은 지출 등록 요청에 `multipart/form-data`로 함께 올린다(50 MiB).
- 열람·미리보기·다운로드는 `FileStore.verified`가 S3 객체를 EC2로 받아 해시를 확인한 뒤 `FileResponse`로 보낸다.
- 따라서 API Gateway 뒤에서는 **10 MB를 넘는 업로드와 응답이 모두 실패**한다. 검증이 30초를 넘는 큰 파일도 실패할 수 있다.
- 구현 범위(제안):
  1. 업로드 세션 응답에 Presigned POST(`staging/<upload-id>`, 정확한 크기)를 추가한다.
  2. `PUT …/content` 대신 `POST …/complete`를 둔다. 202로 응답하고 백그라운드에서 검증한 뒤 최종 키로 복사한다. 기존 상태 조회 API는 재사용한다.
  3. 증빙도 같은 세션 방식으로 바꾼다.
  4. 다운로드는 권한을 확인한 뒤 `VersionId`를 고정한 60초 Presigned GET으로 303 리다이렉트한다. 미리보기 렌더링 결과처럼 작은 응답은 API를 유지한다.
  5. 로컬 모드는 현재 스트리밍 경로를 유지한다.
- 완료 기준은 위 표 3단계와 같다. 다만 일반 자료 경계는 200 MiB와 200 MiB+1 B, 증빙 경계는 50 MiB와 50 MiB+1 B로 시험한다. 서버 검증은 단위·API 테스트로 하고, 실제 랩 업로드는 별도로 보고한다.

## 10. 랩에서 먼저 확인할 명령

랩 터미널 또는 CloudShell(`us-east-1`)에서 조회만 한다. 자격 증명은 채팅·Git에 넣지 않는다.

```bash
aws sts get-caller-identity
aws iam get-instance-profile --instance-profile-name LabInstanceProfile --query 'InstanceProfile.Roles[].RoleName'
aws iam get-role --role-name LabRole --query 'Role.Arn'
aws apigatewayv2 get-apis
aws secretsmanager list-secrets --max-results 1
aws scheduler list-schedules --max-results 1
aws cloudfront list-distributions 2>&1 | head -3   # 거부되면 CloudFront 미지원 확인
aws ec2 describe-availability-zones --query 'AvailabilityZones[].ZoneName'
aws rds describe-db-engine-versions --engine postgres \
  --query 'DBEngineVersions[?starts_with(EngineVersion, `17.`)].EngineVersion'
```

VPC Link를 처음 만들면 `AWSServiceRoleForAPIGateway`가 자동 생성된다. 실패하면 한 번 다시 시도한다(랩 안내의 서비스 역할 재시도 지침).

## 11. 미결정·위험

| ID | 내용 | 결정 전 기준 |
| --- | --- | --- |
| O-05 | 이번 랩의 예산 금액과 비용 부담 | 시연 스택만 켜고 매 세션 종료 시 삭제 |
| O-08 | 채팅·활동 로그 보존 기간, 개인정보 | 가상 자료만 사용, TTL 없이 랩 종료 전 내보내기 |
| O-14 (신규 P) | Notion Calendar 앱 연동 여부·방식 | 미구현. 자체 캘린더 유지 |
| O-15 (신규 P) | 간부 웹 편집 대상 페이지·권한자 | 미구현 |
| O-16 (신규 P) | AI 질의 임베딩을 어디서 계산할지: EC2 CPU의 소형 임베딩 모델, PC 작업기 왕복, 1차는 키워드 검색만 | 로컬 개발에서 정확도·지연을 비교한 뒤 결정 |
| 위험 | VPC Link 서비스 연결 역할 생성이 랩에서 거부될 수 있음 | 대안: 퍼블릭 ALB + HTTP는 사용하지 않는다. 시연을 로컬 HTTPS로 대체하고 사유를 기록 |
| 위험 | API Gateway → ALB 구간은 VPC 내부 HTTP | 도메인과 ACM이 없어 받아들인 예외. 운영 시 TLS 적용 |
| 위험 | 단일 NAT·단일 AZ RDS | 시연용 예산 예외. 고가용성 시연 대상에서 제외 |

## 12. 템플릿 배포 절차 (us-east-1)

랩 세션을 시작한 뒤 AWS 콘솔의 CloudFormation에서 진행한다. 비밀 값은 Secrets Manager에만 두고 화면 캡처·채팅·Git에 넣지 않는다.

### 최초 1회

1. **base 스택 생성**: [base.yaml](../infra/aws-academy/learner-lab/base.yaml)을 업로드하고, 스택 이름은 `yeonieum-base`로 한다. `PostgresVersion`은 10절 명령으로 확인한 17.x 버전을 쓴다. RDS를 만드는 데 10~15분이 걸린다. Outputs에서 `SiteOrigin`과 `ReleaseBucket`을 확인한다.
2. **릴리스 만들기·올리기**: 로컬 Docker에서 `bash infra/aws-academy/package-release.sh local-data/academy-release-<날짜>`를 실행하거나 CI 산출물 `aws-academy-<커밋>`을 받는다. 폴더에 `release.id`, `SHA256SUMS`, `images-<SHA256>.tar.gz`(약 200 MB), `deploy-<SHA256>.sh`가 생긴다. 두 파일을 원래 파일명 그대로 `s3://<ReleaseBucket>/releases/<release.id 값>/`에 올린다. S3 콘솔에서 올리거나, 랩 자격 증명을 설정한 AWS CLI에서 다음을 실행한다.

   ```bash
   aws s3 cp local-data/academy-release-<날짜>/ "s3://<ReleaseBucket>/releases/$(cat local-data/academy-release-<날짜>/release.id)/" \
     --recursive --exclude '*' --include 'images-*.tar.gz' --include 'deploy-*.sh'
   ```

   2026-12-11 이전에 만든 릴리스는 이미지 안에 `PYTHONPATH`가 없다. 그래서 5단계의 관리자 생성 명령이 모듈을 찾지 못하므로 새로 패키징한다.
3. **compute 스택 생성(릴리스 포함)**: [compute.yaml](../infra/aws-academy/learner-lab/compute.yaml)을 업로드한다. 스택 이름은 `yeonieum-compute`, `BaseStackName`은 `yeonieum-base`로 둔다. `ReleaseId`는 `release.id` 값, `ImagesSha256`·`InstallerSha256`은 `SHA256SUMS`의 해당 줄 값을 넣는다. 새 EC2는 다음 순서로 동작한다.
   1. Docker와 psql을 설치한다.
   2. 마스터 비밀로 `yeonieum_app` 역할을 만들거나 비밀번호를 맞춘다. 이 단계는 여러 대가 동시에 실행해도 안전하다.
   3. 설정 파일을 쓰고, 체크섬을 확인한 설치 스크립트로 컨테이너를 띄운다.

   RDS가 아직 시작 중이면 최대 5분 동안 다시 시도한다. 스택 생성이 끝나도 앱이 준비되기까지 몇 분이 더 걸린다. 앱 DB 계정을 만드는 수동 단계는 없다.
   - `ReleaseId`를 비워 두면 Docker·psql만 설치된 EC2가 EC2 상태 확인으로 유지된다. 네트워크만 먼저 확인할 때 쓴다.
   - Stage나 대시보드 생성이 CloudWatch Logs 전송이나 대시보드 권한 문제로 실패하면 스택이 롤백된다. 그때는 `DemoObservability=disabled`로 다시 만든다. 스케일링 정책과 경보는 영향을 받지 않는다.
4. **확인**:
   1. `<SiteOrigin>/api/health`가 `{"status":"ok","mode":"sandbox","database":"postgresql"}`를 반환해야 한다.
   2. **EC2 → Target Groups → Targets**에서 `Healthy` 1대를 확인한다.
   3. 실패하면 Session Manager로 EC2에 접속해 `/var/log/cloud-init-output.log`와 `sudo docker logs yeonieum-sandbox-api`를 확인한다. 이 로그에는 비밀번호가 출력되지 않는다.
5. **최초 관리자**: 정상 EC2 한 곳의 Session Manager에서 `sudo docker exec -it yeonieum-sandbox-api python -m yeonieum.modules.access.bootstrap_admin`을 실행한다. 비밀번호는 실행하는 사람이 직접 입력하며 채팅·캡처에 남기지 않는다. 이후 계정 등록 흐름은 [AWS Academy 배포 절차](AWS_ACADEMY_DEPLOYMENT.md)의 ‘계정과 자료 등록’과 같다. 자료는 가상 자료만 쓴다.

### 릴리스 교체

1. 새 릴리스를 2단계처럼 올린다.
2. compute 스택을 업데이트해 `ReleaseId`와 체크섬 두 개를 바꾼다. 그룹은 새 시작 템플릿 버전을 가리키지만 기존 EC2는 그대로 남는다.
3. EC2를 교체한다. **Learner Lab은 조직 정책(SCP)으로 `StartInstanceRefresh`를 거부한다.** 2026-12-11에 `AccessDenied`(explicit deny in a service control policy)로 확인했다. 그래서 용량을 잠시 늘렸다가 줄이는 방법으로 끊김 없이 교체한다.

   ```bash
   # 새 시작 템플릿 버전으로 1대를 더 띄운다. 원하는 용량만 2로 바꾸면
   # 트래픽이 없을 때 목표 추적 축소 경보가 곧바로 1로 되돌리므로 최소 용량도 2로 올린다
   aws autoscaling update-auto-scaling-group --auto-scaling-group-name <AutoScalingGroupName> --min-size 2 --desired-capacity 2
   # 새 EC2가 ALB에서 healthy가 된 뒤 최소 용량을 되돌리고, 이전 EC2를 빼면서 원하는 용량을 1로 줄인다
   aws autoscaling update-auto-scaling-group --auto-scaling-group-name <AutoScalingGroupName> --min-size 1
   aws autoscaling terminate-instance-in-auto-scaling-group --instance-id <이전 EC2 ID> --should-decrement-desired-capacity
   ```

   릴리스만 바꿀 때 compute 스택이 없으면(세션 종료로 삭제한 상태) 교체 없이 새 값으로 compute를 생성하면 된다.

   이 두 활동은 원인이 `user request`인 수동 변경이다. 따라서 오토 스케일링 시연 결과로 세지 않는다(`scaling-evidence.py`가 manual change로 표시). 교체가 끝나고 그룹이 1대로 안정된 뒤에 시연을 시작한다.

### 매 세션

| 시점 | 작업 |
| --- | --- |
| 시작 | RDS가 중지 상태면 시작해 `available`이 될 때까지 기다린다 → `yeonieum-compute`를 마지막 `ReleaseId`와 체크섬으로 생성 → `/api/health`와 정상 대상 1대 확인 |
| 종료 | `yeonieum-compute` 삭제(NAT·ALB·EC2 과금 중지) → RDS 중지 → 랩 종료 |
| 보존 | RDS 스냅샷과 S3 버전은 base에 남는다. 공개 주소(`SiteOrigin`)는 base의 API ID라 바뀌지 않는다 |

#### 학교 메일 인증 가입 설정 (C-45, 선택)

랩은 Amazon SES를 거부하므로 전용 발송 계정(예: Gmail, 2단계 인증 후 ‘앱 비밀번호’ 발급)의 SMTP를 쓴다. 비밀번호는 템플릿 매개변수에 넣지 않는다.

1. 앱 비밀번호를 Git 밖 임시 파일에 한 줄로 저장한 뒤 비밀로 만든다(파일은 바로 지운다). `aws secretsmanager create-secret --name yeonieum/smtp-password --secret-string file://<임시 파일>`
2. compute를 만들거나 업데이트할 때 `SmtpHost=smtp.gmail.com`, `SmtpPort=587`, `SmtpUsername=<발송 계정 주소>`, `SmtpPasswordSecret=yeonieum/smtp-password`를 더한다. 새 EC2가 부팅 때 비밀을 읽어 `/etc/yeonieum/smtp-password`(소유 10001, 0400)로 쓰고 설치 스크립트가 컨테이너에 읽기 전용으로 붙인다.
3. 이 기능은 2026-12-13 이후 릴리스(설치 스크립트 포함)부터 들어 있다. 매개변수를 비우면 메일 가입 버튼이 숨고 초대 코드 가입만 남는다. 실제 발송은 계정 설정 뒤 랩에서 확인한다.

#### 다음 세션 재개 명령 (2026-12-11 종료 기준)

> **2026-12-13 갱신**: 사용자 승인으로 RDS를 시작하고 릴리스 `bd6a746…`(CI 산출물 `aws-academy-bd6a746…`, 체크섬 확인)을 릴리스 버킷에 올린 뒤 `yeonieum-compute`를 생성했다. HTTPS `/api/health`가 `{"status":"ok","mode":"sandbox","database":"postgresql"}`를 반환했고 ALB 대상 1대가 healthy가 됐다. 새 경로(`/api/handovers/mailbox`, `/api/knowledge/status`)는 로그인 전 401, 웹 묶음에 새 화면이 들어 있음을 확인했다. 아래 명령은 이 릴리스 값으로 바꿨다. 학교 LLM 키는 AWS에 넣지 않았으므로 AI 자료 찾기는 발췌 요약으로 동작한다. 이전 릴리스 `94433fb8…`는 롤백용으로 버킷에 남아 있다.

2026-12-11 11:44 UTC에 `yeonieum-compute`를 삭제하고 RDS를 `stopped`로 만들었다. 남은 것은 base 스택(VPC·게이트웨이 엔드포인트·RDS 저장소·S3·DynamoDB·SNS·SQS·비밀 2개·HTTP API)뿐이고, EC2·NAT·EIP·ALB·VPC Link·EBS는 0개로 확인했다. 큐 4개는 모두 비어 있다. RDS는 **2026-12-18 11:44 UTC 무렵 자동으로 다시 시작**되므로 그 전에 세션이 없다면 랩을 켜서 다시 중지한다.

랩을 시작하고 새 자격 증명을 `~/.aws/credentials`에 넣은 뒤 다음 순서로 실행한다.

```bash
aws rds start-db-instance --db-instance-identifier yeonieum-base-database-gobjijncf36w
aws rds wait db-instance-available --db-instance-identifier yeonieum-base-database-gobjijncf36w
aws cloudformation create-stack --stack-name yeonieum-compute \
  --template-body file://infra/aws-academy/learner-lab/compute.yaml \
  --on-failure DO_NOTHING \
  --parameters ParameterKey=BaseStackName,ParameterValue=yeonieum-base \
    ParameterKey=ReleaseId,ParameterValue=bd6a746dc6621af0865edb9560ee58d528c994f1 \
    ParameterKey=ImagesSha256,ParameterValue=3feb7e25d1150e48ea5c583c96f07187e5b2eacc92bc3b1c1ba434ce5593b213 \
    ParameterKey=InstallerSha256,ParameterValue=779c382b1cb82ab51b1c2325d9f24412078a139db60d34a046a60adc10072b30
aws cloudformation wait stack-create-complete --stack-name yeonieum-compute
```

나머지 파라미터(`t3.small`, `MaxInstances=2`, `LabInstanceProfile`, `DemoObservability=enabled`)는 템플릿 기본값과 같다. 스택이 끝난 뒤 앱이 뜨기까지 몇 분 더 걸린다. 주소는 그대로 `https://l4bcldjipa.execute-api.us-east-1.amazonaws.com`이며 `/api/health`와 정상 대상 1대를 확인한다. 관리자 계정·자료는 RDS와 S3에 남아 있으므로 다시 만들지 않는다. 롤백용 이전 릴리스(`0bdd0548…`)도 릴리스 버킷에 남아 있다.

오토 스케일링 시연은 [오토 스케일링 시연](AWS_ACADEMY_SCALING_DEMO.md)을 따른다. 부하 대상은 base의 `SiteOrigin`이고, 그룹·지표 값은 compute 스택 Outputs에서 확인한다.

### 알려진 한계

- 일반 자료의 업로드·다운로드는 2026-12-15에 S3 Presigned 방식으로 바꿨다(9절 3단계). **예산 증빙(multipart)은 아직 API가 중계하므로 10 MB를 넘으면 API Gateway에서 거절된다.**
- 공식 일정 Lambda가 없어 임시로 EC2 앱이 학사일정 캐시를 갱신한다(`YEONIEUM_EXTERNAL_SYNC=1`, 9절 6단계). 공휴일은 공공데이터포털 인증키가 없어 연결 대기다.
- 자료 알림의 SNS → SQS 경로와 활동 로그 소비자(Lambda)는 2026-12-15에 실제 자료 등록으로 확인했다(9절 4단계). 채팅 테이블은 아직 사용하는 앱 코드가 없다.
- 컨테이너 로그는 EC2 로컬 Docker 로그다. CloudWatch Logs 전송(`awslogs`)은 후속이다. API Gateway 접근 로그만 CloudWatch에 14일 보존된다.
- 세션이 끝나면 EC2가 정지되고, 그룹이 이를 비정상으로 보고 교체한다. 2026-12-11에 관측한 기록:
  - 세션이 꺼져 있던 07:16~07:32 UTC에 교체 실행이 `Client.InternalError`로 5회 실패했다.
  - 세션을 다시 켜자 07:48:31에 새 인스턴스가 시작됐고, 07:53:42에 ALB `healthy`가 됐다.
  - 이 교체 활동은 스케일링 결과가 아니다. 인스턴스 ID가 바뀌므로 Session Manager 대상도 다시 확인한다.
- VPC Link 생성 때 서비스 연결 역할 생성이 거부되면 compute 스택이 실패한다. 이 경우 11절 위험 항목대로 중단하고 사유를 기록한다.
- 2026-12-11 첫 base 생성 실패 기록:
  - **원인**: SQS 큐 정책 하나의 문장에 큐 두 개를 넣었다. SQS는 문장마다 리소스를 하나만 받는다. cfn-lint는 이 오류를 잡지 못했다.
  - **수정**: 큐마다 정책을 따로 둔다.
  - **롤백이 멈춘 이유**: 롤백할 때 시작 중이던 RDS는 스냅샷을 만들 수 없었다. 릴리스 버킷도 미리 올린 파일 때문에 비어 있지 않았다. 그래서 RDS가 `available`이 될 때까지 기다린 뒤 스냅샷 없이 삭제했다. 버킷을 비우고 스택을 지웠으며, `Retain` 정책으로 남은 빈 버킷 1개와 테이블 2개도 지웠다.
  - **이후 원칙**: 생성은 `--on-failure DO_NOTHING`으로 하고 원인을 본 뒤 정리한다. 릴리스는 큐 정책 같은 빠른 자원이 성공한 것을 확인한 뒤 올린다.

## 참고

- [API Gateway HTTP API 사설 통합(VPC Link)](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-develop-integrations-private.html) · [HTTP API 할당량(10 MB, 30초)](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-quotas.html)
- [WebSocket API 할당량](https://docs.aws.amazon.com/apigateway/latest/developerguide/limits.html) · [WebSocket 채팅 예제](https://docs.aws.amazon.com/apigateway/latest/developerguide/websocket-api-chat-app.html)
- [S3 Presigned POST 정책 조건](https://docs.aws.amazon.com/AmazonS3/latest/API/sigv4-HTTPPOSTConstructPolicy.html) · [S3 보안 모범사례](https://docs.aws.amazon.com/AmazonS3/latest/userguide/security-best-practices.html)
- [SNS → SQS 팬아웃](https://docs.aws.amazon.com/sns/latest/dg/sns-sqs-as-subscriber.html) · [SQS DLQ](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html) · [Lambda SQS 최대 동시성](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-scaling.html)
- [Transactional Outbox 패턴](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html)
- [OWASP Password Storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)
- [EC2 Auto Scaling 목표 추적](https://docs.aws.amazon.com/autoscaling/ec2/userguide/as-scaling-target-tracking.html) · [Well-Architected 비용 최적화](https://docs.aws.amazon.com/wellarchitected/latest/cost-optimization-pillar/welcome.html)
