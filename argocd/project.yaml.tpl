# Argo CD 프로젝트: 이 저장소에서, ai-cp2-01 namespace로만 배포를 허용
# __REPO_URL__은 scripts/cd.py가 실제 주소로 바꿔서 적용한다
apiVersion: argoproj.io/v1alpha1
kind: AppProject
metadata:
  name: ai-cp2-01
  namespace: argocd
spec:
  description: ai-cp2-01 EKS Auto Mode coin-alert (WEB/WAS/collector)
  sourceRepos:
    - "__REPO_URL__"
  destinations:
    - namespace: ai-cp2-01
      server: https://kubernetes.default.svc
  clusterResourceWhitelist:
    - group: ""
      kind: Namespace
    - group: eks.amazonaws.com
      kind: IngressClassParams
    - group: networking.k8s.io
      kind: IngressClass
  namespaceResourceWhitelist:
    - group: "*"
      kind: "*"
  orphanedResources:
    warn: true
    ignore:
      # 스크립트가 만드는 것들 (Git에 없는 게 정상)
      - kind: Secret
        name: rds-secret
      - kind: Secret
        name: dummy-token
      - kind: ConfigMap
        name: db-init-sql
