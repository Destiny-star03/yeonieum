# AWS Academy 샌드박스 배포

> **Learner Lab 사용 시**: Learner Lab에서는 CloudFront를 쓸 수 없다(랩에서 거부 확인). API Gateway 진입, 전용 VPC, 스택 분리 등 변경 사항은 [AWS Learner Lab 3계층 설계안](AWS_LEARNER_LAB_ARCHITECTURE.md)(2026-12 랩 확인)을 먼저 따른다.

연이음의 AWS Academy Cloud Architecting 샌드박스는 랩이 배정한 리전을 사용한다. CloudFront의 기본 HTTPS 주소로 접속하면 VPC 원본인 내부 Application Load Balancer(ALB)가 Caddy 웹과 FastAPI를 실행하는 EC2로 요청을 전달한다. EC2 Auto Scaling 그룹은 Amazon Linux `t3.small`을 1~2대 운영한다. RDS PostgreSQL `db.t3.micro` Single-AZ에 계정과 업무 데이터를 저장한다. 비공개 S3에는 자료와 회계 증빙, DynamoDB에는 공식 일정 캐시를 저장한다.

첫 실행은 운영자가 등록한 최초 `ADMIN`부터 시작한다. 기본 단체 5개와 역할 정의는 업무 설정으로 초기화한다. 가입 계정, 자료, 증빙, 행사와 일정은 사용자가 화면에서 등록한다. 기존 로컬 DB·파일은 이전하지 않는다. 학교 SSO와 이메일 발송 없이 일회용 코드로 초대한다. 학교 실데이터와 실제 학생 개인정보는 임시 랩에 가져오지 않는다.

## 랩에서 먼저 확인할 항목

랩 페이지의 **Start Lab**이 완료된 뒤 제공된 터미널에서 확인한다. 이 단계는 조회다. 랩 토큰, `vockey` 개인 키와 DB 비밀번호는 채팅·GitHub·배포 로그에 넣지 않는다.

```bash
aws sts get-caller-identity
aws iam list-instance-profiles --query 'InstanceProfiles[].InstanceProfileName'
aws iam get-role --role-name AWSServiceRoleForCloudFrontVPCOrigin --query 'Role.RoleName'
aws iam get-role --role-name AWSServiceRoleForRDS --query 'Role.RoleName'
aws iam get-role --role-name AWSServiceRoleForAutoScaling --query 'Role.RoleName'
aws iam get-role --role-name AWSServiceRoleForElasticLoadBalancing --query 'Role.RoleName'
aws rds describe-db-engine-versions --engine postgres \
  --query 'DBEngineVersions[?starts_with(EngineVersion, `17.`)].EngineVersion'
aws ec2 describe-managed-prefix-lists \
  --filters Name=prefix-list-name,Values=com.amazonaws.global.cloudfront.origin-facing \
  --query 'PrefixLists[].PrefixListId'
```

- EC2에 연결 가능한 기존 인스턴스 프로파일이 필요하다. SSM 등록, DB 비밀번호의 `ssm:GetParameter` 및 KMS 복호화, 파일 버킷의 `s3:PutObject`·`s3:GetObject`, 릴리스 버킷의 `s3:GetObject`, 일정 테이블의 `dynamodb:GetItem`·`dynamodb:PutItem` 권한을 확인한다. 랩 운영자에게는 SecureString 등록 권한이 필요하다. 랩에서 서비스 연결 역할을 생성할 수 있는지, 기존 역할을 사용할 수 있는지, 인스턴스 역할을 전달할 수 있는지 확인한다.
- 기존 VPC에서 서로 다른 AZ의 프라이빗 앱 서브넷 두 개와 RDS 서브넷 두 개를 고른다. IP와 라우팅이 충분한 경우 같은 서브넷 쌍을 사용할 수 있다. 두 앱 서브넷 모두 ALB 노드·CloudFront ENI·EC2용 IP 여유가 필요하다. VPC에 CloudFront VPC 원본용 인터넷 게이트웨이가 연결돼 있어야 한다. 앱 EC2에는 공인 IP를 할당하지 않는다.
- NAT 없이 시작할 때는 두 앱 서브넷의 라우팅 테이블에 S3·DynamoDB 게이트웨이 엔드포인트를 연결한다. Amazon Linux 패키지 버킷에도 접근할 수 있어야 한다. SSM 인터페이스 엔드포인트용 보안 그룹은 두 앱 서브넷에서 들어오는 HTTPS를 허용하고, 프라이빗 DNS를 켠다. `ssm`, `ssmmessages`와 리전·에이전트에 필요한 `ec2messages`를 확인한다.
- 시연 시작 설정은 `YEONIEUM_EXTERNAL_SYNC=0`이다. 공식 일정의 실시간 동기화를 운영하려면 외부 HTTPS 출구와 동기화 작업의 실행 위치가 필요하다.

[CloudFront VPC 원본](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-vpc-origins.html) · [SSM 엔드포인트](https://docs.aws.amazon.com/systems-manager/latest/userguide/setup-create-vpc.html) · [S3·DynamoDB 게이트웨이 엔드포인트](https://docs.aws.amazon.com/vpc/latest/privatelink/gateway-endpoints.html)

## 최초 인프라와 앱 DB 준비

1. CloudFormation 콘솔에서 [stack.yaml](../infra/aws-academy/stack.yaml)을 업로드한다. 확인한 VPC·서브넷·프로파일·프리픽스 목록과 RDS PostgreSQL 17 버전을 선택하고 RDS 관리자 비밀번호를 콘솔에 직접 입력한다. 최초 생성에서는 `ReleaseId`, `ImagesSha256`, `InstallerSha256`을 비워 둔다. 스택 생성 후 Outputs의 `AutoScalingGroupName`으로 EC2 1대를 찾고 Systems Manager에 `Online`으로 표시되는지 확인한다.
2. [RDS 공개 CA 번들](https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem)을 비공개 릴리스 버킷에 `setup/rds-ca.pem`으로 업로드한다. EC2의 SSM 세션에서 아래 명령을 실행해 앱 전용 PostgreSQL 계정을 만든다. 첫 번째 비밀번호 프롬프트는 RDS 관리 비밀번호이며 `\password`는 `yeonieum_app`에서 사용할 별도의 비밀번호다.

   ```bash
   aws s3 cp 's3://YOUR-RELEASE-BUCKET/setup/rds-ca.pem' /tmp/yeonieum-rds-ca.pem --region YOUR-LAB-REGION
   psql 'host=YOUR-RDS-ENDPOINT dbname=yeonieum user=yeonieum_admin sslmode=verify-full sslrootcert=/tmp/yeonieum-rds-ca.pem' -W
   ```

   ```sql
   CREATE ROLE yeonieum_app LOGIN;
   \password yeonieum_app
   GRANT CONNECT ON DATABASE yeonieum TO yeonieum_app;
   GRANT USAGE, CREATE ON SCHEMA public TO yeonieum_app;
   \q
   ```

3. 같은 리전의 **Systems Manager → Parameter Store**에서 Outputs의 `DatabasePasswordParameter` 경로에 `SecureString`을 만든다. 값은 `yeonieum_app`의 비밀번호다. 새 EC2는 이 값을 인스턴스 역할로 가져와 컨테이너에 읽기 전용 파일로 전달한다. 나머지 설정은 CloudFormation이 생성한다.

## 사용자가 실행하는 앱 배포

GitHub Actions는 자동 검사 통과 후 두 Docker 이미지와 체크섬을 `aws-academy-<커밋>` 산출물로 만든다. 로컬 작업으로 시연할 때는 저장소 루트에서 Git Bash 또는 Bash를 열어 패키지를 만들 수 있다. 로컬 릴리스 ID는 두 이미지 ID와 설치 스크립트 체크섬에서 계산한다.

```bash
mkdir -p local-data
bash infra/aws-academy/package-release.sh local-data/academy-release
```

1. 패키지의 `release.id`와 `SHA256SUMS`를 확인한다. 체크섬이 포함된 `images-<SHA256>.tar.gz`와 `deploy-<SHA256>.sh`를 원래 파일명으로 `ReleaseBucket`의 `releases/<릴리스 ID>/` 아래에 업로드한다. 새 EC2도 같은 주소를 사용하므로 현재 배포 또는 복구에 쓸 객체를 보관한다.
2. CloudFormation 콘솔에서 스택을 업데이트하고 `ReleaseId`, `ImagesSha256`, `InstallerSha256`을 채운다. 각각 `release.id`의 내용, 이미지 아카이브 체크섬, 설치 스크립트 체크섬을 사용한다. 새 EC2는 파일 이름에 해당하는 SHA-256을 확인한 뒤 컨테이너를 기동한다.
3. **EC2 → Auto Scaling Groups → Instance management**에서 현재 EC2의 Launch Template 버전이 그룹의 버전과 같은지 확인한다. 이전 버전의 EC2가 남아 있고 교체가 진행 중이지 않으면 **Instance refresh**를 시작한다. 1대에 배포할 때 최소 정상 비율 100%, 최대 정상 비율 200%로 새 EC2가 준비된 뒤 기존 EC2를 교체한다. 최초 설치용 EC2는 ALB 상태 확인 전환 시 교체될 수 있다. 두 버전이 한동안 함께 실행되면 새 웹 번들의 파일 요청이 이전 인스턴스에서 404를 반환할 수 있으므로 교체 완료 후 시연을 시작한다.
4. **EC2 → Target Groups → Targets**에서 정상 대상을 확인한 뒤 Outputs의 `SiteOrigin`과 `/api/health`에 접속한다. API 응답은 `{"status":"ok","mode":"sandbox","database":"postgresql"}`이다. 실패 시 해당 EC2의 `/var/log/cloud-init-output.log`와 컨테이너 로그를 확인한다. 이전 앱 버전으로 복구하려면 CloudFormation에 이전 릴리스 ID와 체크섬을 적용하고 인스턴스를 교체한다. RDS와 S3의 복구 절차는 별도로 적용한다.

## 계정과 자료 등록

1. 정상 EC2의 SSM 세션 한 곳에서 최초 한 번만 `sudo docker exec -it yeonieum-sandbox-api python -m yeonieum.modules.access.bootstrap_admin`을 실행한다. 정한 아이디와 비밀번호로 로그인한다.
2. **선생님 초대 코드 발급**을 눌러 선생님에게 코드만 전달한다. 코드는 24시간 안에 한 번 사용할 수 있다. 선생님이 가입하면 ADMIN이 **선생님 운영 권한 부여**를 누른다.
3. 선생님은 **조직 · 권한**에서 회원 초대 코드를 발급한다. 가입자가 나타나면 소속을 승인하고, 기존 역할 부여 흐름에서 업무 권한을 정한다. 가입 승인 대기에는 업무 API를 사용할 수 없다. 선생님의 개인 보관 자료와 민감 증빙 열람은 각 업무의 기존 권한 정책을 따른다.
4. 가입·권한 부여 이후 자료실에서 필요한 파일을 등록한다. API가 접근을 확인한 뒤 S3 파일의 크기와 체크섬을 검증한다. DB 작업 실패로 참조되지 않는 S3 객체가 생길 수 있다. 점검 시 DB의 참조와 대조하고, 원본·이전 버전에 대한 삭제를 실행하기 전에 백업을 확인한다.

## 구동 시간과 보존

월 40시간을 시연 기준으로 잡는다. 잠시 쉬는 동안 앱 그룹을 중지하려면 운영자가 Auto Scaling 그룹의 최소·원하는·최대 용량을 모두 0으로 설정한 뒤 RDS를 중지한다. 재시연할 때 RDS를 먼저 시작하고 그룹을 최소 1대·원하는 1대·최대 2대로 복구한다. RDS의 자동 재시작 일정과 랩 종료 후 유지 조건은 랩에서 확인한다. 앱 중지 중에도 ALB, 네트워크 엔드포인트, 스토리지와 스냅샷의 비용이 발생할 수 있다. 데이터 백업이 필요하면 RDS 덤프·스냅샷과 S3 객체 버전을 함께 보존한다. 스택을 제거하기 전에 릴리스 버킷을 비우고, DB 비밀번호 파라미터·보존된 문서 버킷·RDS 스냅샷은 랩 운영자가 보존할 범위를 확인하고 정리한다.

실제 콘솔 캡처와 부하 시험 절차는 [오토 스케일링 시연 가이드](AWS_ACADEMY_SCALING_DEMO.md)를 따른다.
