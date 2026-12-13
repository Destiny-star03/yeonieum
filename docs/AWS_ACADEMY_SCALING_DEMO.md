# AWS Academy 오토 스케일링 시연

같은 AWS Academy 랩과 리전에서 다음 세 가지가 보이는 **실제 AWS Management Console 화면**을 촬영한다. 앱의 HTTPS 주소, 스케일링 트리거, 인스턴스 증가 결과다. 시연 영상과 발표자료에는 아래 순서의 실제 화면과 실제로 관측한 수치만 넣는다. 예상 시간이나 목표값을 결과처럼 쓰지 않는다.

| 환경 | 템플릿 | 공개 주소 (`SiteOrigin`) | 그룹·지표 Outputs |
| --- | --- | --- | --- |
| **Learner Lab (현재 대상)** | [learner-lab/base.yaml](../infra/aws-academy/learner-lab/base.yaml) + [compute.yaml](../infra/aws-academy/learner-lab/compute.yaml) | base 스택 Outputs의 `https://<api-id>.execute-api.us-east-1.amazonaws.com` | compute 스택 Outputs |
| Cloud Architecting 샌드박스 (기존) | [stack.yaml](../infra/aws-academy/stack.yaml) | 같은 스택의 `https://<id>.cloudfront.net` | 같은 스택 Outputs |

배포 절차와 정상 대상 확인은 Learner Lab이면 [3계층 설계안 12절](AWS_LEARNER_LAB_ARCHITECTURE.md#12-템플릿-배포-절차-us-east-1), 샌드박스이면 [AWS Academy 배포 가이드](AWS_ACADEMY_DEPLOYMENT.md)를 따른다.

## 트리거 설정

- Auto Scaling 그룹은 최소 1대, 최대 2대다. Learner Lab compute 스택의 `MaxInstances` 기본값이 2다.
- 정책은 **Target tracking**이다. 지표는 ALB의 `ALBRequestCountPerTarget`, 목표값은 **대상 1대당 분당 120 요청**이다.
- AWS가 이 정책의 상향 경보(`TargetTracking-<그룹>-AlarmHigh-…`)와 하향 경보(`…-AlarmLow-…`)를 만들고 관리한다. 경보가 몇 분 연속 목표를 넘어야 전환되는지는 **CloudWatch → Alarms**의 경보 상세에 표시된 조건을 그대로 캡처한다. [EC2 Auto Scaling 목표 추적 정책](https://docs.aws.amazon.com/autoscaling/ec2/userguide/as-scaling-target-tracking.html)
- 부하 스크립트는 `/index.html`에 초당 4개를 일정한 간격으로 보낸다. 대상이 1대일 때 분당 약 240개가 목표다. 이 경로는 Caddy가 정적 파일로 응답하고 DB를 사용하지 않는다. 여러 연결이 하나의 일정을 나눠 보내므로, 한국에서 `us-east-1`까지 요청 하나가 0.25초보다 오래 걸려도 요청률이 떨어지지 않는다.
- 2대가 되면 대상당 약 120개로 목표값과 같아진다. 그래서 부하가 이어지는 동안에는 더 늘어나거나 줄어들지 않고, 부하를 멈추면 하향 경보 조건이 충족된 뒤 1대로 돌아간다.

## 시연 전 준비 (Learner Lab)

1. **정상 상태 확인**. `<SiteOrigin>/api/health`가 `{"status":"ok","mode":"sandbox","database":"postgresql"}`를 반환해야 한다. 그룹은 원하는 용량 1, `InService` 1대, ALB 대상 `Healthy` 1대여야 한다. 진행 중인 Instance refresh나 활동이 없어야 한다. 배포 직후라면 교체 활동이 끝난 뒤 시작한다.
2. **대시보드 열기**. **CloudWatch → Dashboards → `yeonieum-compute-scaling`**(compute 스택 Outputs의 `ScalingDashboardName`)을 연다. 시간대는 **UTC**, 범위는 1시간, 자동 새로 고침은 1분으로 둔다. 한 화면에 다음이 같은 시간축으로 나온다. 트리거(대상당 요청 수와 목표선 120), 그룹 용량(Desired·InService·Pending), ALB 정상 대상 수, 전체 요청 수와 5xx. `DemoObservability=disabled`로 만들었으면 대시보드가 없다. 이때는 CloudWatch **Metrics**에서 같은 지표를 직접 고른다.
3. **녹화 준비**. 터미널은 UTC 시각이 찍히는 스크립트 출력을 그대로 녹화한다. 콘솔 오른쪽 위 계정 메뉴의 **계정 ID와 사용자 이름**, 랩 자격 증명 화면, Secrets Manager 값은 화면에 나오지 않게 가리거나 자른다.
4. 캡처 파일은 Git에 올리지 않는 `local-data/scaling-capture-<날짜>/`에 아래 이름으로 저장한다. 발표에 쓸 파일만 따로 복사한다.

## 부하 주기와 캡처 순서

| 순서 | 파일 이름 | 콘솔 위치 | 담을 내용 |
| --- | --- | --- | --- |
| 1 | `01-cfn-outputs.png` | CloudFormation → base·compute → Outputs | `SiteOrigin`, `AutoScalingGroupName`, `ScalingDashboardName`, 리전 |
| 2 | `02-app-https.png` | 브라우저 | `https://…execute-api…` 주소의 자물쇠 표시와 로그인 화면, `/api/health` 응답 |
| 3 | `03-asg-policy.png` | EC2 → Auto Scaling Groups → **Automatic scaling** | 정책 유형, `ALBRequestCountPerTarget`, 목표값 120 |
| 4 | `04-before-capacity.png` | 같은 그룹 → **Details**, **Instance management** | 원하는 용량 1(최소 1, 최대 2), `InService` 1대 |
| 5 | `05-before-targets.png` | EC2 → Target Groups → **Targets** | `Healthy` 1대 |
| 6 | `06-load-terminal.png` | 터미널 | 시작 줄과 분별 `http_200`·`failures` (UTC) |
| 7 | `07-trigger-metric.png` | 대시보드 또는 Metrics | 대상당 요청 수(Sum, 1분)가 목표선 120을 넘는 구간 |
| 8 | `08-trigger-alarm.png` | CloudWatch → Alarms → `TargetTracking-…-AlarmHigh-…` → **History** | `OK → In alarm` 전환과 UTC 시각, 경보 조건 |
| 9 | `09-result-activity.png` | Auto Scaling 그룹 → **Activity** | `Launching a new EC2 instance`, 상태 `Successful`, 원인(위 경보가 정책을 실행해 1→2로 변경), 시작·종료 시각 |
| 10 | `10-result-instances.png` | **Instance management** | `InService` 2대 |
| 11 | `11-result-targets.png` | Target Groups → **Targets** | `Healthy` 2대 |
| 12 | `12-result-dashboard.png` | 대시보드 | 같은 시간대에 요청량 상승 → 용량 1→2 → 정상 대상 1→2 |
| 13 | `13-app-after.png` | 브라우저 | 증가 후에도 로그인과 앞서 등록한 가상 자료 조회가 되는 화면 |
| 14 (선택) | `14-scale-in.png` | Activity, 대시보드 | 부하 종료 후 `AlarmLow` 전환, `Terminating` 활동, `InService` 1대 복귀 |

진행 방법:

1. **부하 전**. 1~5번을 캡처한다.
2. **부하 시작**. Python 3.11 이상이 있는 로컬 PC에서 실행한다. Learner Lab은 새 EC2가 Docker 설치와 이미지 적재를 마칠 때까지 시간이 더 걸리므로 10분을 권장한다. 시작 시각을 녹화에 남긴다.

   ```bash
   python infra/aws-academy/scaling-demo.py https://<api-id>.execute-api.us-east-1.amazonaws.com --minutes 10
   ```

   1분마다 `minute=N http_200=… failures=… not_sent=… p50_ms=… p95_ms=…`가 출력된다. `not_sent`가 0보다 크면 응답이 5초 넘게 밀린 것이다. 한 분에 실패가 10건 이상이면 스크립트가 멈춘다. 먼저 `/api/health`와 대상 상태를 확인한다. 기존 샌드박스는 `https://<id>.cloudfront.net`을 넣으면 같은 방식으로 동작한다. `http://127.0.0.1:<포트>`는 로컬 리허설 전용이며 AWS 증거가 아니다.

3. **트리거 확인**. 7·8번을 캡처한다. CloudWatch 그래프에 실제 측정값이 나타날 때까지 기다린다. 대상이 1대일 때 실측 요청량이 분당 120개 이하이면 경보가 울리지 않는다. 이때는 그 값을 그대로 기록하고 원인(네트워크, 실패 응답 등)을 확인한 뒤 다시 실행한다. [ALB CloudWatch 지표](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-cloudwatch-metrics.html)
4. **결과 확인**. 9~13번을 캡처한다. 두 번째 EC2가 `InService`여도 앱이 아직 초기화 중일 수 있다. ALB 대상이 `Healthy` 2대가 될 때까지 기다린다.
5. **부하 종료**. 스크립트의 `stopped` 시각을 기록한다. 발표 일정 안에 축소가 관측되면 14번을 캡처하고, 관측하지 못했으면 마지막으로 확인한 상태와 시각을 적는다.
6. **실측 기록**. 아래 수집 스크립트로 같은 시간대의 수치를 저장한다.

## 성공 판정과 제외 규칙

- **성공**: 같은 시간대에 다음 네 가지를 모두 관측해야 한다.
  1. 상향 경보가 `In alarm`으로 전환됨
  2. 그 경보가 정책을 실행했다고 원인에 적힌 활동이 `Successful`
  3. EC2 `InService` 2대
  4. ALB `Healthy` 2대
- **제외**: 활동 원인이 다음 중 하나이면 오토 스케일링 결과로 세지 않는다. 그런 활동이 시연 시간대에 섞였으면 다시 시연한다.
  - `user request`: 콘솔이나 CLI에서 원하는 용량·최소·최대를 바꾼 경우
  - `instance refresh`: 배포 교체
  - 상태 확인 실패에 따른 교체
- 시연 중에는 원하는 용량을 직접 바꾸지 않는다. 릴리스 교체(용량 2 → 이전 EC2 제거, 설계안 12절)는 시연 전에 끝내고, 그룹이 1대로 안정된 뒤 시작한다.

## 실측 기록 스크립트

[scaling-evidence.py](../infra/aws-academy/scaling-evidence.py)는 조회(Describe/Get) API만 호출한다. 랩 자격 증명이 설정된 AWS CLI v2(로컬 또는 CloudShell)에서 부하 종료 후 실행한다.

```bash
python infra/aws-academy/scaling-evidence.py local-data/scaling-evidence-<날짜> --stack yeonieum-compute --minutes 90
```

결과 폴더에는 `evidence.json`(원본 응답)과 `summary.md`가 생긴다. `summary.md`에는 다음이 들어 있다.

- UTC 분 단위 표: 대상당 요청 수, 정상 대상 수, 원하는 용량, `InService`
- 목표 추적 경보의 상태 전환 이력
- 시간대 안의 스케일링 활동과 원인 분류: 정책 / 수동 변경(제외) / Instance refresh(제외) / 상태 교체(제외)
- 수집 시점의 그룹·대상 상태

12자리 계정 ID는 가려서 저장한다. 발표자료의 수치는 이 파일과 캡처 화면이 서로 일치할 때만 쓴다. 기존 샌드박스는 `--stack`에 그 스택 이름을 넣는다.

## 발표 영상 또는 슬라이드 편집 순서

전체 발표 구성은 [발표 준비](AWS_ACADEMY_PRESENTATION.md)를 따른다. 여기에는 교수님 안내, 12분 흐름, 구조 화면 A 시리즈, 영상 버전, 질의응답이 정리되어 있다. 아래 장면은 그 가운데 스케일링 부분이다.

| 장면 | 실제 캡처 | 설명에 넣을 값 (실측) |
| --- | --- | --- |
| 1. AWS 배포 | 01, 02 | 리전, 스택 이름, HTTPS 주소 형식(API Gateway 기본 도메인), `/api/health` 결과 |
| 2. 구성 | 03, 04, 05 | 정책 목표 120/분/대상, 최소 1·최대 2, 시작 시 정상 대상 1대 |
| 3. 트리거 | 06, 07, 08 | 분별 실측 요청량, 경보 전환 UTC 시각 |
| 4. 결과 | 09, 10, 11, 12 | 활동 시작·종료 UTC 시각, `Successful`, `InService` 2대, `Healthy` 2대 |
| 5. 서비스 유지 | 13 | 증가 후에도 로그인·가상 자료 조회 정상 |
| 6. 축소 (선택) | 14 | 실제 축소 시각 또는 마지막 관측 상태 |

슬라이드에 넣기 전에 화면에서 계정 ID, 사용자 이름, 비밀 값, 학생 개인정보가 보이는 영역을 확인한다. 테스트 계정과 자료는 가상 자료만 사용한다.

## 시연 후

비용을 막기 위해 바로 정리한다. Learner Lab은 compute 스택 삭제 → RDS 중지 → 랩 종료 순서로 한다([설계안 12절](AWS_LEARNER_LAB_ARCHITECTURE.md#매-세션)).
