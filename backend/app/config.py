from dataclasses import dataclass
import os
from pathlib import Path
from typing import Optional

from backend import site_config

PROJECT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    runtime_mode: str = "demo"
    environment: str = "production"
    database: Optional[Path] = None
    data_dir: Path = PROJECT / "data"
    duty_mode: str = "sample"
    push_mode: str = "simulated"
    tgc_provider: str = ""
    robot_url: str = ""
    robot_group_id: str = ""
    robot_response_verifier: str = ""
    robot_response_verifier_configured: bool = False
    help_url: str = ""
    feedback_url: str = ""
    duty_calendar_url: str = ""
    duty_signin_url: str = ""

    def __post_init__(self):
        if self.runtime_mode not in ("demo", "production"):
            raise ValueError("OPS_MODE / RUN_MODE 只支持 demo 或 production")
        database = self.database if self.database is not None else PROJECT / ".runtime" / (
            "ops.sqlite3" if self.runtime_mode == "demo" else "ops-production.sqlite3")
        object.__setattr__(self, "database", Path(database))

    @property
    def test_tools_enabled(self):
        return self.runtime_mode == "demo" and self.environment == "test"

    @classmethod
    def from_env(cls):
        return cls(
            runtime_mode=os.environ.get("OPS_MODE", site_config.RUN_MODE),
            environment=os.environ.get("OPS_ENV", "production"),
            database=Path(os.environ["OPS_DB_PATH"]) if "OPS_DB_PATH" in os.environ else None,
            data_dir=Path(os.environ.get("OPS_DATA_DIR", str(cls.data_dir))),
            duty_mode=os.environ.get("OPS_DUTY_MODE", "sample"),
            push_mode=os.environ.get("OPS_PUSH_MODE", "simulated"),
            tgc_provider=os.environ.get("OPS_TGC_PROVIDER", ""),
            robot_url=os.environ.get("OPS_ROBOT_URL", site_config.ROBOT_URL),
            robot_group_id=os.environ.get("OPS_ROBOT_GROUP_ID", site_config.ROBOT_GROUP_ID),
            robot_response_verifier=os.environ.get("OPS_ROBOT_RESPONSE_VERIFIER", ""),
            robot_response_verifier_configured=site_config.ROBOT_RESPONSE_VERIFIER_CONFIGURED,
            help_url=site_config.HELP_URL,
            feedback_url=site_config.FEEDBACK_URL,
            duty_calendar_url=getattr(site_config, "DUTY_CALENDAR_URL", ""),
            duty_signin_url=getattr(site_config, "DUTY_SIGNIN_URL", ""),
        )
