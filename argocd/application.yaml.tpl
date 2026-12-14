# Argo CD Application: CD 레포의 k8s/overlays/dev를 감시하다가 바뀌면 자동 배포 (Auto Sync)
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: ai-cp2-01
  namespace: argocd
  finalizers:
    - resources-finalizer.argocd.argoproj.io
spec:
  project: ai-cp2-01
  source:
    repoURL: "__REPO_URL__"
    targetRevision: "__BRANCH__"
    path: k8s/overlays/dev
  destination:
    server: https://kubernetes.default.svc
    namespace: ai-cp2-01
  syncPolicy:
    automated:
      enabled: true
      prune: true
      selfHeal: true
      allowEmpty: false
    syncOptions:
      - CreateNamespace=true
      - ApplyOutOfSyncOnly=true
      - PruneLast=true
      - RespectIgnoreDifferences=true
    retry:
      limit: 5
      refresh: true
      backoff:
        duration: 10s
        factor: 2
        maxDuration: 3m
  # HPA가 바꾸는 replicas는 Git과 달라도 되돌리지 않는다
  ignoreDifferences:
    - group: apps
      kind: Deployment
      jsonPointers:
        - /spec/replicas
  revisionHistoryLimit: 10
