#!/usr/bin/env python3
"""CD 레포 스크립트: Argo CD·DB 초기화·모니터링·시연 도구 (Windows cmd / Mac / Linux 공통).

CD 레포(mini_project_01_cd) 폴더에서 실행한다.
먼저 CI 레포(옆 폴더 mini_project_01)에서 python scripts/infra.py apply 로 인프라가 있어야 한다.
terraform 출력과 db/*.sql은 옆 폴더 mini_project_01에서 읽는다 (다른 곳이면 set CI_REPO_DIR=경로).

  처음 한 번
    python scripts/cd.py bootstrap      아래를 순서대로 (images → argocd → rds-secret → dummy-token → init-db → apps)
      python scripts/cd.py images       overlay 이미지 주소를 ECR 주소로 채움 (git commit·push 필요)
      python scripts/cd.py argocd       Argo CD 설치
      python scripts/cd.py rds-secret   Secrets Manager의 RDS 비밀번호 → k8s Secret rds-secret
      python scripts/cd.py dummy-token  PC 더미 생성기용 토큰을 새로 만들어 k8s Secret dummy-token에 넣고 화면에 1번 보여 줌
      python scripts/cd.py init-db      db/schema.sql·seed.sql + 더미 사용자 100명을 RDS에 넣음
      python scripts/cd.py apps         Argo CD 프로젝트·Application 등록 → 자동 배포 시작
    python scripts/cd.py daily-now      일 캔들 수집을 지금 1번 더 실행 (collector가 시작할 때도 1번 함)
    python scripts/cd.py monitoring     Prometheus/Grafana Application 등록 (Argo CD에서 수동 Sync)

  확인·시연
    python scripts/cd.py status         Argo CD·Pod·HPA·collector 로그·ALB 주소
    python scripts/cd.py watch          HPA·Pod·CPU·노드를 2초마다 (오토스케일링 시연)
    python scripts/cd.py argocd-ui      Argo CD 화면 https://localhost:8080 (+ admin 비밀번호)
    python scripts/cd.py grafana        Grafana 화면 http://localhost:3000 (+ admin 비밀번호)

  정리
    python scripts/cd.py destroy        Argo CD와 앱 정리 (인프라 삭제는 CI 레포의 scripts/infra.py destroy)
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]                     # CD 레포 (mini_project_01_cd)
# CI 레포(mini_project_01) 위치: 기본은 옆 폴더. 다르면 CI_REPO_DIR 환경변수로 지정
CI_ROOT = Path(os.environ.get("CI_REPO_DIR", ROOT.parent / "mini_project_01")).resolve()
INFRA = CI_ROOT / "terraform"                                  # terraform output을 읽는 곳
DB_DIR = CI_ROOT / "db"                                        # schema.sql, seed.sql
CD = ROOT
OVERLAY = CD / "k8s" / "overlays" / "dev" / "kustomization.yaml"
APP_NAMESPACE = "ai-cp2-01"
ARGOCD_VERSION = os.environ.get("ARGOCD_VERSION", "v3.4.6")
IMAGE_KEYS = {"dashboard": "DASHBOARD_IMAGE", "detector": "DETECTOR_IMAGE", "collector": "COLLECTOR_IMAGE"}
# CD 레포에 git origin이 아직 없을 때 쓰는 주소 (다르면 set CD_REPO_URL=...)
DEFAULT_REPO_URL = "https://github.com/chooiie66/mini_project_01_cd.git"


# ─────────────────────────────
# 공통
# ─────────────────────────────
def log(msg: str) -> None:
    print(f"[cd] {msg}", flush=True)


def exe(name: str) -> str:
    path = shutil.which(name)
    if not path:
        sys.exit(f"[ERROR] '{name}' 명령을 찾을 수 없어요. 설치하고 PATH에 넣어 주세요.")
    return path


def run(args: list[str], check: bool = True, capture: bool = False, input_text: str | None = None,
        cwd: Path | None = None) -> subprocess.CompletedProcess:
    args = [exe(args[0]), *args[1:]]
    return subprocess.run(args, check=check, cwd=cwd, input=input_text, text=True,
                          encoding="utf-8", errors="replace",
                          stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.PIPE if capture else None)


def kubectl(*args: str, capture: bool = False, check: bool = True, input_text: str | None = None):
    return run(["kubectl", *args], capture=capture, check=check, input_text=input_text)


def apply_yaml(text: str) -> None:
    kubectl("apply", "-f", "-", input_text=text)


_outputs: dict | None = None


def tf_out() -> dict:
    global _outputs
    if _outputs is None:
        r = run(["terraform", f"-chdir={INFRA}", "output", "-json"], capture=True, check=False)
        if r.returncode != 0 or not r.stdout.strip() or r.stdout.strip() == "{}":
            sys.exit("[ERROR] terraform 출력이 없어요. 먼저 CI 레포에서 python scripts/infra.py apply")
        _outputs = {k: v.get("value") for k, v in json.loads(r.stdout).items()}
    return _outputs


def ensure_kubeconfig() -> None:
    out = tf_out()
    run(["aws", "eks", "update-kubeconfig", "--region", out["aws_region"], "--name", out["cluster_name"]],
        capture=True)


def repo_url() -> str:
    """git origin 주소를 Argo CD가 읽을 https 주소로 (git@github.com:a/b.git → https://github.com/a/b.git)."""
    url = os.environ.get("CD_REPO_URL")
    if not url:
        r = run(["git", "remote", "get-url", "origin"], capture=True, check=False, cwd=ROOT)
        url = r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else DEFAULT_REPO_URL
    m = re.match(r"git@github\.com:(.+)", url)
    if m:
        url = "https://github.com/" + m.group(1)
    url = re.sub(r"https://[^@/]+@github\.com/", "https://github.com/", url)  # 주소에 박힌 토큰 제거
    return url if url.endswith(".git") else url + ".git"


def branch() -> str:
    return os.environ.get("CD_BRANCH", "main")


def render(template: Path) -> str:
    return (template.read_text(encoding="utf-8")
            .replace("__REPO_URL__", repo_url()).replace("__BRANCH__", branch()))


def secret_value(namespace: str, name: str, key: str) -> str:
    raw = kubectl("get", "secret", name, "-n", namespace, "-o", f"jsonpath={{.data.{key}}}",
                  capture=True).stdout.strip()
    return base64.b64decode(raw).decode("utf-8")


# ─────────────────────────────
# 처음 한 번
# ─────────────────────────────
def cmd_images(args) -> None:
    """overlay의 이미지 주소를 terraform이 만든 ECR 주소로 바꾼다 (태그 기본 dev-latest)."""
    urls = tf_out()["ecr_repository_urls"]
    text = OVERLAY.read_text(encoding="utf-8")
    for app, key in IMAGE_KEYS.items():
        pattern = re.compile(rf"(-\s+name:\s*{key}\s*\n\s+newName:\s*)\S+(\s*\n\s+newTag:\s*)\S+")
        text, n = pattern.subn(rf"\g<1>{urls[app]}\g<2>{args.tag}", text)
        if n != 1:
            sys.exit(f"[ERROR] {OVERLAY}에서 {key} 블록을 찾지 못했어요.")
        log(f"{key} = {urls[app]}:{args.tag}")
    OVERLAY.write_text(text, encoding="utf-8")
    log("overlay 수정 완료 → Argo CD는 Git을 읽으므로 commit·push 해야 반영돼요:")
    log('  git add k8s/overlays/dev/kustomization.yaml && git commit -m "chore(cd): ECR 이미지 주소" && git push')


def cmd_argocd(_args) -> None:
    ensure_kubeconfig()
    apply_yaml(kubectl("create", "namespace", "argocd", "--dry-run=client", "-o", "yaml", capture=True).stdout)
    url = f"https://raw.githubusercontent.com/argoproj/argo-cd/{ARGOCD_VERSION}/manifests/install.yaml"
    # 큰 CRD 때문에 server-side apply
    kubectl("apply", "-n", "argocd", "--server-side", "--force-conflicts", "-f", url)
    log("Argo CD Pod 준비를 기다리는 중 (최대 15분)...")
    kubectl("wait", "--for=condition=Available", "deployment", "--all", "-n", "argocd", "--timeout=15m")
    kubectl("rollout", "status", "statefulset/argocd-application-controller", "-n", "argocd", "--timeout=15m")
    log(f"Argo CD {ARGOCD_VERSION} 설치 완료")


def cmd_rds_secret(_args) -> None:
    """Secrets Manager의 RDS 관리자 비밀번호를 읽어 k8s Secret rds-secret을 만든다 (Git에는 안 남음)."""
    ensure_kubeconfig()
    out = tf_out()
    secret = json.loads(run(["aws", "secretsmanager", "get-secret-value", "--region", out["aws_region"],
                             "--secret-id", out["rds_master_secret_arn"], "--query", "SecretString",
                             "--output", "text"], capture=True).stdout)
    values = {
        "DB_HOST": out["rds_endpoint"],
        "DB_PORT": str(out["rds_port"]),
        "DB_NAME": out["rds_db_name"],
        "DB_USER": secret["username"],
        "DB_PASSWORD": secret["password"],
    }
    apply_yaml(kubectl("create", "namespace", APP_NAMESPACE, "--dry-run=client", "-o", "yaml",
                       capture=True).stdout)
    manifest = {
        "apiVersion": "v1", "kind": "Secret", "type": "Opaque",
        "metadata": {"name": "rds-secret", "namespace": APP_NAMESPACE,
                     "labels": {"app.kubernetes.io/part-of": "ai-cp2-01"}},
        "stringData": values,
    }
    apply_yaml(json.dumps(manifest))
    log(f"{APP_NAMESPACE}/rds-secret 생성 (DB_HOST={values['DB_HOST']}, DB_NAME={values['DB_NAME']})")


def cmd_dummy_token(_args) -> None:
    """PC 더미 생성기(live_dummy)용 토큰. 새로 만들어 Secret dummy-token에 넣고, was를 재시작해 반영한다."""
    ensure_kubeconfig()
    token = secrets.token_urlsafe(24)
    apply_yaml(kubectl("create", "namespace", APP_NAMESPACE, "--dry-run=client", "-o", "yaml",
                       capture=True).stdout)
    apply_yaml(json.dumps({
        "apiVersion": "v1", "kind": "Secret", "type": "Opaque",
        "metadata": {"name": "dummy-token", "namespace": APP_NAMESPACE,
                     "labels": {"app.kubernetes.io/part-of": "ai-cp2-01"}},
        "stringData": {"DUMMY_TOKEN": token},
    }))
    # 이미 떠 있는 was가 있으면 새 토큰을 읽도록 재시작 (처음이면 아직 없어서 넘어감)
    kubectl("rollout", "restart", "deployment/was", "-n", APP_NAMESPACE, check=False, capture=True)
    log(f"{APP_NAMESPACE}/dummy-token 생성. PC에서 live_dummy를 돌릴 때 이 값을 쓰세요 (채팅·파일에 적지 마세요):")
    print(f"  set DUMMY_TOKEN={token}")
    print(f"  python dummy\\live_dummy.py --api {alb_url() or 'http://<ALB 주소>'}")
    log("다시 보려면: kubectl get secret dummy-token -n ai-cp2-01 -o jsonpath={.data.DUMMY_TOKEN} (base64)")


def cmd_init_db(args) -> None:
    """mysql 클라이언트 Job으로 schema.sql·seed.sql과 더미 사용자를 RDS에 넣는다. 여러 번 해도 안전."""
    ensure_kubeconfig()
    users_sql = "USE coin_alert;\nINSERT IGNORE INTO users (user_id, user_name, is_dummy) VALUES\n" + ",\n".join(
        f"  ({i}, 'user_{i:03d}', 1)" for i in range(1, args.users + 1)) + ";\n"
    with tempfile.TemporaryDirectory() as tmp:
        users_file = Path(tmp) / "users.sql"
        users_file.write_text(users_sql, encoding="utf-8")
        cm = kubectl("create", "configmap", "db-init-sql", "-n", APP_NAMESPACE,
                     f"--from-file=01-schema.sql={DB_DIR / 'schema.sql'}",
                     f"--from-file=02-seed.sql={DB_DIR / 'seed.sql'}",
                     f"--from-file=03-users.sql={users_file}",
                     "--dry-run=client", "-o", "yaml", capture=True).stdout
    apply_yaml(cm)
    kubectl("delete", "job", "db-init", "-n", APP_NAMESPACE, "--ignore-not-found", "--wait=true")
    mysql = 'mysql -h"$DB_HOST" -P"$DB_PORT" -u"$DB_USER" -p"$DB_PASSWORD" --default-character-set=utf8mb4'
    job = {
        "apiVersion": "batch/v1", "kind": "Job",
        "metadata": {"name": "db-init", "namespace": APP_NAMESPACE},
        "spec": {
            "backoffLimit": 3, "ttlSecondsAfterFinished": 3600,
            "template": {"spec": {
                "restartPolicy": "Never",
                "containers": [{
                    "name": "mysql", "image": "mysql:8.0",
                    "envFrom": [{"secretRef": {"name": "rds-secret"}}],
                    "command": ["sh", "-c",
                                f"set -e; for f in /sql/*.sql; do echo \"[db-init] $f\"; {mysql} < \"$f\"; done; "
                                f"{mysql} coin_alert -e 'SHOW TABLES; SELECT COUNT(*) AS users FROM users;'"],
                    "volumeMounts": [{"name": "sql", "mountPath": "/sql"}],
                }],
                "volumes": [{"name": "sql", "configMap": {"name": "db-init-sql"}}],
            }},
        },
    }
    apply_yaml(json.dumps(job))
    log("db-init Job 실행 중 (최대 5분)...")
    ok = kubectl("wait", "--for=condition=complete", "job/db-init", "-n", APP_NAMESPACE, "--timeout=5m",
                 check=False).returncode == 0
    kubectl("logs", "job/db-init", "-n", APP_NAMESPACE, check=False)
    if not ok:
        sys.exit("[ERROR] DB 초기화 실패. 위 로그를 확인하세요 (rds-secret이 있는지, RDS가 available인지).")
    log("DB 초기화 완료")


def cmd_apps(_args) -> None:
    """Argo CD에 프로젝트·Application을 등록한다. 이후 CD 레포의 k8s/overlays/dev가 바뀌면 자동 배포."""
    ensure_kubeconfig()
    url = repo_url()
    token = os.environ.get("ARGOCD_GITHUB_TOKEN")
    if token:
        # 비공개 저장소: Argo CD가 읽을 수 있게 읽기 토큰 등록
        secret = {
            "apiVersion": "v1", "kind": "Secret",
            "metadata": {"name": "coin-alert-repository", "namespace": "argocd",
                         "labels": {"argocd.argoproj.io/secret-type": "repository"}},
            "stringData": {"type": "git", "url": url,
                           "username": os.environ.get("ARGOCD_GITHUB_USERNAME", "git"), "password": token},
        }
        apply_yaml(json.dumps(secret))
        log("비공개 저장소 접근 토큰 등록")
    else:
        log("ARGOCD_GITHUB_TOKEN이 없어 공개 저장소로 등록합니다 (비공개면 토큰을 넣고 다시 실행)")
    if "CHANGE_ME" in OVERLAY.read_text(encoding="utf-8"):
        log("⚠ overlay 이미지 주소가 아직 CHANGE_ME예요. python scripts/cd.py images 후 commit·push 하세요.")
    apply_yaml(render(CD / "argocd" / "project.yaml.tpl"))
    apply_yaml(render(CD / "argocd" / "application.yaml.tpl"))
    log(f"Argo CD Application 등록: {url} ({branch()}) k8s/overlays/dev → {APP_NAMESPACE}")
    log("상태 확인: python scripts/cd.py status")


def cmd_bootstrap(args) -> None:
    cmd_images(args)
    cmd_argocd(args)
    cmd_rds_secret(args)
    cmd_dummy_token(args)
    cmd_init_db(args)
    cmd_apps(args)
    log("bootstrap 완료. overlay 변경을 commit·push하면, 이미지가 ECR에 올라간 뒤(GitHub Actions) Argo CD가 배포해요. "
        "상태 확인: python scripts/cd.py status")


def cmd_daily_now(_args) -> None:
    """일 캔들 수집을 지금 1번 (collector Pod 안에서 python main.py daily). loop도 시작할 때 1번 하므로 보통은 필요 없다."""
    ensure_kubeconfig()
    kubectl("exec", "deploy/collector", "-n", APP_NAMESPACE, "--", "python", "main.py", "daily", check=False)


def cmd_monitoring(_args) -> None:
    ensure_kubeconfig()
    apply_yaml(render(CD / "argocd" / "monitoring-application.yaml.tpl"))
    log("ai-cp2-01-monitoring 등록 완료. Argo CD 화면(python scripts/cd.py argocd-ui)에서 SYNC를 눌러 설치하세요.")


# ─────────────────────────────
# 확인·시연
# ─────────────────────────────
def alb_url() -> str:
    host = kubectl("get", "ingress", "public-alb", "-n", APP_NAMESPACE, "-o",
                   "jsonpath={.status.loadBalancer.ingress[0].hostname}", capture=True, check=False).stdout.strip()
    return f"http://{host}" if host else ""


def cmd_status(_args) -> None:
    ensure_kubeconfig()
    for title, cmd in [
        ("Argo CD Application", ["get", "applications", "-n", "argocd", "-o", "wide"]),
        ("앱 리소스", ["get", "pods,svc,ingress,hpa,pdb", "-n", APP_NAMESPACE, "-o", "wide"]),
        ("collector 최근 로그", ["logs", "deploy/collector", "-n", APP_NAMESPACE, "--tail=5"]),
    ]:
        print(f"\n===== {title} =====", flush=True)
        kubectl(*cmd, check=False)
    url = alb_url()
    print(f"\n대시보드: {url}" if url else "\nALB 주소가 아직 없어요 (Ingress 생성 후 2~3분 걸림)")


def cmd_watch(args) -> None:
    ensure_kubeconfig()
    try:
        while True:
            os.system("cls" if os.name == "nt" else "clear")
            for title, cmd in [("HPA", ["get", "hpa", "-n", APP_NAMESPACE]),
                               ("POD", ["get", "pods", "-n", APP_NAMESPACE, "-o", "wide"]),
                               ("POD CPU/MEM", ["top", "pods", "-n", APP_NAMESPACE]),
                               ("NODE", ["get", "nodes"])]:
                print(f"========== {title} ==========", flush=True)
                kubectl(*cmd, check=False)
                print(flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass


def port_forward(namespace: str, target: str, ports: str) -> None:
    log("종료: Ctrl+C")
    try:
        kubectl("port-forward", "-n", namespace, target, ports, check=False)
    except KeyboardInterrupt:
        pass


def cmd_argocd_ui(_args) -> None:
    ensure_kubeconfig()
    print("Argo CD  https://localhost:8080  (인증서 경고는 '고급 → 계속')")
    print("ID: admin")
    print("PW:", secret_value("argocd", "argocd-initial-admin-secret", "password"))
    port_forward("argocd", "svc/argocd-server", "8080:443")


def cmd_grafana(_args) -> None:
    ensure_kubeconfig()
    print("Grafana  http://localhost:3000")
    print("ID: admin")
    print("PW:", secret_value("monitoring", "kube-prometheus-stack-grafana", "admin-password"))
    port_forward("monitoring", "svc/kube-prometheus-stack-grafana", "3000:80")


# ─────────────────────────────
# 정리
# ─────────────────────────────
def cmd_destroy(args) -> None:
    ensure_kubeconfig()
    if not args.yes and input("Argo CD와 앱(ALB 포함)을 지울까요? (yes 입력): ").strip() != "yes":
        sys.exit("[cd] 취소했어요.")
    for app in ["ai-cp2-01-monitoring", "ai-cp2-01"]:
        kubectl("delete", "application", app, "-n", "argocd", "--ignore-not-found", "--wait=true",
                "--timeout=15m", check=False)
    kubectl("delete", "appproject", "ai-cp2-01", "-n", "argocd", "--ignore-not-found", check=False)
    for ns in [APP_NAMESPACE, "monitoring", "argocd"]:
        kubectl("delete", "namespace", ns, "--ignore-not-found", "--wait=true", "--timeout=15m", check=False)
    log("Argo CD와 앱 정리 완료. AWS 인프라는 CI 레포에서 python scripts/infra.py destroy 로 지우세요.")


def main() -> None:
    ap = argparse.ArgumentParser(description="CD 쪽 스크립트 (Argo CD, DB 초기화, 모니터링, 시연)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, func, *opts):
        p = sub.add_parser(name)
        for o in opts:
            o(p)
        p.set_defaults(func=func)

    tag = lambda p: p.add_argument("--tag", default="dev-latest", help="이미지 태그 (기본 dev-latest)")
    users = lambda p: p.add_argument("--users", type=int, default=100, help="더미 사용자 수")
    yes = lambda p: p.add_argument("--yes", action="store_true", help="확인 질문 없이 진행")
    interval = lambda p: p.add_argument("--interval", type=float, default=2.0)
    add("bootstrap", cmd_bootstrap, tag, users)
    add("images", cmd_images, tag)
    add("argocd", cmd_argocd)
    add("rds-secret", cmd_rds_secret)
    add("init-db", cmd_init_db, users)
    add("apps", cmd_apps)
    add("daily-now", cmd_daily_now)
    add("monitoring", cmd_monitoring)
    add("status", cmd_status)
    add("watch", cmd_watch, interval)
    add("argocd-ui", cmd_argocd_ui)
    add("grafana", cmd_grafana)
    add("dummy-token", cmd_dummy_token)
    add("destroy", cmd_destroy, yes)
    args = ap.parse_args()
    try:
        args.func(args)
    except subprocess.CalledProcessError as e:
        sys.exit(f"[ERROR] 명령 실패 (코드 {e.returncode}): {' '.join(map(str, e.cmd))}")


if __name__ == "__main__":
    main()
