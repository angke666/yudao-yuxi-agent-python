"""核对同一部署的 API、worker 镜像及其容器内运行源码。"""
import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    """读取要验收的已提交源码。"""
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def check(containers, revision):
    """校验运行容器的镜像身份、发布标签及 Python 文件内容。"""
    rev = git("rev-parse", "--verify", revision + "^{commit}").decode().strip()
    entries = git("ls-tree", "-rz", rev, "backend/yuxi").split(b"\0")
    expected = {}
    for item in filter(None, entries):
        meta, path = item.split(b"\t", 1)
        if path.endswith(b".py"):
            expected[path.decode().removeprefix("backend/")] = meta.split()[2].decode()
    if not expected:
        raise ValueError("提交中没有运行源码")
    # git stores the object hash of a blob header followed by its exact bytes.
    algorithm = git("rev-parse", "--show-object-format").decode().strip()
    scan = """import hashlib,json,pathlib,sys
root=pathlib.Path('/app')
def blob(p):
    b=p.read_bytes()
    return hashlib.new(sys.argv[1],b'blob '+str(len(b)).encode()+b'\\0'+b).hexdigest()
print(json.dumps({str(p.relative_to(root)):blob(p) for p in (root/'yuxi').rglob('*.py')}))
"""
    images = set()
    roles = {}
    for container in containers:
        raw = subprocess.check_output(["docker", "container", "inspect", "--format",
            '{{json .State.Running}} {{.Image}} {{index .Config.Labels "org.opencontainers.image.revision"}} {{index .Config.Labels "com.docker.compose.project"}} {{index .Config.Labels "com.docker.compose.service"}}', container], text=True)
        fields = raw.strip().split()
        if len(fields) != 5 or fields[0] != "true" or fields[2] != rev:
            raise ValueError(f"{container}: 运行状态或镜像发布标签不匹配")
        roles.setdefault(fields[3], set()).add(fields[4])
        mounts = json.loads(subprocess.check_output(["docker", "container", "inspect", "--format", "{{json .Mounts}}", container]))
        if any(m["Destination"] in ("/", "/app", "/app/yuxi") or m["Destination"].startswith("/app/yuxi/") for m in mounts):
            raise ValueError(f"{container}: 挂载覆盖了发布镜像中的引擎源码")
        images.add(fields[1])
        actual = json.loads(subprocess.check_output(["docker", "exec", container, "python", "-c", scan, algorithm]))
        if actual != expected:
            raise ValueError(f"{container}: 容器运行源码与提交不一致")
        print(container, rev, fields[1], len(actual), "Python files")
    if any(not {"api", "worker"} <= observed for observed in roles.values()):
        raise ValueError("每个 Compose 项目均须包含运行中的 API 与 worker")
    if len(images) != 1:
        raise ValueError("API 与 worker 使用了不同镜像")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument("containers", nargs="+", help="至少包含 API 和 worker，可同时检查多个副本")
    args = parser.parse_args()
    if len(set(args.containers)) < 2:
        parser.error("需要至少两个不同容器")
    try:
        check(args.containers, args.revision)
    except ValueError as error:
        sys.exit(str(error))
