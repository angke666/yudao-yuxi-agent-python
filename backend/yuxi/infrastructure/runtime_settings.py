"""进程环境变量与运行目录配置。"""

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


def get_secret(name: str) -> str:
    """优先保留部署显式提供的凭据，缺省时读取 Compose 只读挂载的凭据文件。"""
    value = os.getenv(name)
    path = os.getenv(f"{name}_FILE")
    if value or not path:
        return value or ""
    return Path(path).read_text().rstrip("\r\n")


def get_public_url(name: str = "YUXI_PUBLIC_URL") -> str:
    """读取部署固定的公开站点来源，不接受路径或请求头推导。"""
    value = os.getenv(name, "")
    parsed = urlsplit(value)
    _ = parsed.port  # 读取 port 会触发 urlsplit 对非法端口的校验
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or any(c.isspace() for c in value)
    ):
        raise ValueError(f"{name} 必须为公开站点来源，不含路径、查询参数或凭据")
    return f"{parsed.scheme}://{parsed.netloc}"


def get_int_env(name: str, default: int, *, minimum: int = 1) -> int:
    """读取有下界的整数环境变量，配置非法时显式失败。"""
    raw_value = os.getenv(name, str(default)).strip()
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer, got {raw_value!r}") from exc
    if value < minimum:
        raise RuntimeError(f"{name} must be >= {minimum}, got {value}")
    return value


def get_required_approval_tools() -> tuple[str, ...]:
    """读取部署方要求人工审批的精确工具名，配置错误时停止启动或构图。"""
    raw = os.getenv("YUXI_REQUIRED_APPROVAL_TOOLS", "")
    if not raw:
        return ()
    names = tuple(name.strip() for name in raw.split(","))
    if not all(re.fullmatch(r"[\w.-]+", name) for name in names):
        raise ValueError("YUXI_REQUIRED_APPROVAL_TOOLS 必须为逗号分隔的工具名，只能包含字母、数字、下划线、点和连字符")
    return names


@dataclass(frozen=True)
class StudioBridgeSettings:
    """芋道工作台委托与托管执行授权的部署配置。"""

    tenant_id: str
    instance_id: str
    signing_key: str
    authz_url: str
    authz_key: str
    authz_cache_seconds: int
    metering_key: str = ""
    app_ids: tuple[str, ...] = ()

    @property
    def meter_key(self) -> str:
        """计量委托密钥；未单独配置时沿用工作台签名密钥，便于分步轮换。"""
        return self.metering_key or self.signing_key

    @property
    def managed_execution(self) -> bool:
        """是否配置了 worker 回查芋道员工权限的服务端点。"""
        return bool(self.authz_url)


_APP_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}")


def _parse_app_tenants(raw: str, tenant_id: str) -> tuple[str, ...]:
    """解析逗号分隔的 app_id=tenant 绑定；单实例只服务本人租户的 APP。"""
    app_ids: list[str] = []
    parts = [part.strip() for part in raw.split(",")]
    if any(not part for part in parts):
        raise ValueError("YUXI_YUDAO_APP_TENANTS 必须为逗号分隔的 app_id=tenant，不能有空项")
    for part in parts:
        app_id, sep, tenant = part.partition("=")
        app_id, tenant = app_id.strip(), tenant.strip()
        if not sep or not _APP_ID_PATTERN.fullmatch(app_id) or not tenant.isdecimal():
            raise ValueError("YUXI_YUDAO_APP_TENANTS 必须为逗号分隔的 app_id=tenant")
        if app_id in {"studio", "creation", "assistant"}:
            raise ValueError(f"YUXI_YUDAO_APP_TENANTS 的 APP 不能使用保留空间名：{app_id}")
        if app_id in app_ids:
            raise ValueError(f"YUXI_YUDAO_APP_TENANTS 的 APP 重复：{app_id}")
        if tenant != tenant_id:
            raise ValueError("YUXI_YUDAO_APP_TENANTS 的租户必须等于 YUXI_STUDIO_TENANT_ID")
        app_ids.append(app_id)
    return tuple(app_ids)


def get_studio_bridge_settings() -> StudioBridgeSettings | None:
    """读取芋道委托配置；未配置时返回 None，部分或非法配置时停止启动。"""
    tenant = os.getenv("YUXI_STUDIO_TENANT_ID", "").strip()
    signing_key = os.getenv("YUXI_STUDIO_SIGNING_KEY", "")
    authz_url = os.getenv("YUXI_YUDAO_AUTHZ_URL", "").strip()
    authz_key = os.getenv("YUXI_YUDAO_AUTHZ_KEY", "")
    app_tenants_raw = os.getenv("YUXI_YUDAO_APP_TENANTS", "").strip()
    metering_key = os.getenv("YUXI_STUDIO_METERING_KEY", "")
    if not (tenant or signing_key or authz_url or authz_key or metering_key or app_tenants_raw):
        return None

    if not tenant.isdecimal():
        raise ValueError("YUXI_STUDIO_TENANT_ID 必须为芋道租户编号")
    if len(signing_key) < 32:
        raise ValueError("YUXI_STUDIO_SIGNING_KEY 至少需要 32 个字符")
    instance = os.getenv("YUXI_INSTANCE_ID", "").strip()
    if not instance:
        raise ValueError("启用芋道委托时必须配置 YUXI_INSTANCE_ID")
    if metering_key and (len(metering_key) < 32 or metering_key in {signing_key, authz_key}):
        raise ValueError("YUXI_STUDIO_METERING_KEY 至少需要 32 个字符，且不能与其他芋道密钥相同")
    if authz_url or authz_key:
        parsed = urlsplit(authz_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("YUXI_YUDAO_AUTHZ_URL 必须为 http(s) 地址")
        if len(authz_key) < 32:
            raise ValueError("YUXI_YUDAO_AUTHZ_KEY 至少需要 32 个字符")
    app_ids = _parse_app_tenants(app_tenants_raw, tenant) if app_tenants_raw else ()
    return StudioBridgeSettings(
        tenant_id=tenant,
        instance_id=instance,
        signing_key=signing_key,
        authz_url=authz_url,
        authz_key=authz_key,
        authz_cache_seconds=get_int_env("YUXI_YUDAO_AUTHZ_CACHE_SECONDS", 30, minimum=0),
        metering_key=metering_key,
        app_ids=app_ids,
    )


def get_runtime_dir() -> Path:
    """读取可丢弃日志与缓存使用的当前进程运行目录。"""
    configured = os.getenv("YUXI_RUNTIME_DIR")
    if configured:
        return Path(configured)
    return Path(tempfile.gettempdir()) / f"yuxi-runtime-{os.getpid()}"


def get_skill_data_dir() -> Path:
    """读取共享与个人 Skill 持久源目录。"""
    configured = os.getenv("YUXI_SKILL_DATA_DIR")
    return Path(configured) if configured else Path("skill-sources")


def get_skill_projection_dir() -> Path:
    """读取用户授权 Skill 只读投影目录。"""
    configured = os.getenv("YUXI_SKILL_PROJECTION_DIR")
    return Path(configured) if configured else Path("skill-projections")


def get_user_data_dir() -> Path:
    """读取用户级实时文件持久目录。"""
    return Path(os.getenv("YUXI_USER_DATA_DIR", "user-data"))
