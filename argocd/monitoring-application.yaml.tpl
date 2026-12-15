# Prometheus / Grafana (kube-prometheus-stack) + 이 저장소의 추가 리소스(ServiceMonitor, 알림 규칙, 대시보드)
# 비용·자원 절약을 위해 자동 Sync는 끄고, 필요할 때 Argo CD 화면에서 수동 Sync 한다
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: ai-cp2-07-monitoring
  namespace: argocd
  finalizers:
    - resources-finalizer.argocd.argoproj.io
spec:
  project: default
  sources:
    # 1) 외부 Helm Chart (버전 고정)
    - repoURL: https://prometheus-community.github.io/helm-charts
      chart: kube-prometheus-stack
      targetRevision: 87.0.1
      helm:
        releaseName: kube-prometheus-stack
        valueFiles:
          - $values/monitoring/kube-prometheus-stack-values.yaml
    # 2) 이 CD 저장소를 values 파일 공급원으로 등록
    - repoURL: "__REPO_URL__"
      targetRevision: "__BRANCH__"
      ref: values
    # 3) 이 CD 저장소의 추가 리소스
    - repoURL: "__REPO_URL__"
      targetRevision: "__BRANCH__"
      path: monitoring/resources
  destination:
    server: https://kubernetes.default.svc
    namespace: monitoring
  syncPolicy:
    automated:
      enabled: false
      prune: true
      selfHeal: true
      allowEmpty: false
    syncOptions:
      - CreateNamespace=true
      # CRD가 생긴 뒤 ServiceMonitor 등을 검사
      - SkipDryRunOnMissingResource=true
      # 큰 CRD의 annotation 크기 제한 회피
      - ServerSideApply=true
    retry:
      limit: 5
      backoff:
        duration: 10s
        factor: 2
        maxDuration: 3m
