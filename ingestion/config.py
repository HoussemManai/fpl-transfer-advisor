"""Settings, read from the .env file (never hard-coded in the code)."""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Which source files the pipeline uses. {gw} is replaced by 1..38.
MASTER_FILES = [
    "players.csv",
    "teams.csv",
    "gameweek_summaries.csv",
    "team_history.csv",
]
GAMEWEEK_FILES = [
    "By Gameweek/GW{gw}/player_gameweek_stats.csv",          # FPL stats per player per gameweek
    "By Tournament/Premier League/GW{gw}/fixtures.csv",       # Premier League fixtures only
    "By Tournament/Premier League/GW{gw}/playermatchstats.csv",
    "By Tournament/Premier League/GW{gw}/shots.csv",
]


@dataclass(frozen=True)
class Settings:
    source_repo: str = os.getenv("SOURCE_REPO", "https://github.com/olbauday/FPL-Core-Insights")
    season: str = os.getenv("SEASON", "2026-2027")
    data_dir: Path = Path(os.getenv("DATA_DIR", "data"))
    pg_host: str = os.getenv("POSTGRES_HOST", "localhost")
    pg_port: int = int(os.getenv("POSTGRES_PORT", "5433"))
    pg_db: str = os.getenv("POSTGRES_DB", "fpl")
    pg_user: str = os.getenv("POSTGRES_USER", "fpl")
    pg_password: str = os.getenv("POSTGRES_PASSWORD", "")

    @property
    def source_dir(self) -> Path:          # local Git checkout of the source (a cache, not raw data)
        return self.data_dir / "source"

    @property
    def raw_dir(self) -> Path:             # raw layer: unchanged copies, one folder per commit
        return self.data_dir / "raw" / f"season={self.season}"

    def tracked_files(self) -> list[str]:
        files = list(MASTER_FILES)
        for gw in range(1, 39):
            files += [f.format(gw=gw) for f in GAMEWEEK_FILES]
        return files


settings = Settings()
