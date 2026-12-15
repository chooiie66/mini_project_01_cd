# mini_project_01_cd — CD 레포 (Argo CD GitOps)

GitHub: `chooiie66/mini_project_01_cd`

수업 `devops_tf_k8s_cd`와 같은 역할이다. 앱 코드는 없고, **무엇을 어떻게 띄울지**만 적어 둔다.
Argo CD는 이 레포의 `k8s/overlays/dev`만 보고, 바뀌면 EKS에 자동 배포한다.

```
mini_project_01 (CI 레포)      코드 push → 이미지 빌드 → ECR
        │ PAT(CD_REPO_TOKEN)로 이미지 태그만 커밋
        ▼
mini_project_01_cd (이 레포)   k8s/overlays/dev 태그 바뀜 → Argo CD 감지 → EKS 배포
```

## 구조
| 폴더 | 내용 | 수업 레포 |
|---|---|---|
| `k8s/base/` | namespace `ai-cp2-07`, IngressClass(ALB), Ingress(`/`), web(dashboard)·was(detector) Deployment/Service/HPA(CPU 60%, 1~3개)/PDB, `detector` Service, collector Deployment 1개(1초 실시간) | `k8s/base/` |
| `k8s/overlays/dev/` | 이미지 주소·태그 (CI가 자동 갱신) | 같음 |
| `argocd/` | AppProject, Application(Auto Sync), 모니터링 Application(수동 Sync) 템플릿 | 같음 |
| `monitoring/` | kube-prometheus-stack 87.0.1 값, ServiceMonitor, 알림 규칙, Grafana 대시보드 | tpl이 가리키던 폴더 (수업 레포엔 없었음) |
| `scripts/cd.py` | bootstrap / images / argocd / rds-secret / dummy-token / init-db / apps / daily-now / monitoring / status / watch / argocd-ui / grafana / destroy | `scripts/*.sh, *.bat` 묶음 |
| `github/` | GitHub Actions 파일 → 처음 한 번 `.github/`로 옮김 | `.github/` |

## 폴더 위치
CI 레포와 **나란히** 둔다. `scripts/cd.py`가 옆 폴더의 `terraform` 출력과 `db/*.sql`을 읽는다.
```
AI_data_engineer_workspace\
├── mini_project_01\      (CI)
└── mini_project_01_cd\   (CD, 이 레포)
```
다른 위치면 `set CI_REPO_DIR=CI레포경로`.

## 실행 순서 (CI 레포에서 인프라 apply 후, 이 폴더에서)
```
python scripts\cd.py bootstrap          (마지막에 PC 더미 생성기용 DUMMY_TOKEN이 1번 화면에 나옴)
git add k8s\overlays\dev\kustomization.yaml & git commit -m "chore(cd): ECR 이미지 주소" & git push
python scripts\cd.py daily-now
python scripts\cd.py status
```
비공개 레포면 Argo CD가 읽을 토큰이 필요하다: `set ARGOCD_GITHUB_TOKEN=읽기권한PAT` 후 `python scripts\cd.py apps`.

## 더미 데이터 (내 PC에서)
더미 생성기는 DB에 직접 붙지 않고 서버 API로 보낸다 (PC → ALB → detector → RDS).
```
(CI 레포 mini_project_01 폴더에서)
set DUMMY_TOKEN=(bootstrap 또는 python scripts\cd.py dummy-token 이 보여 준 값)
python dummy\live_dummy.py --api http://<ALB 주소>
```
