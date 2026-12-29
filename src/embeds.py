"""Karty Discord z nazwą i logo drużyny pobieranymi ze StarterLeague."""
from __future__ import annotations

import json
import time
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

import discord

TZ = ZoneInfo("Europe/Warsaw")
TEAM_ID = 869
DEFAULT_TEAM_NAME = "PINDOLZ"
TEAM_URL = f"https://starterleague.pl/team/{TEAM_ID}"
SITE_URL = "https://starterleague.pl"
_logo_cache: dict[int, tuple[str | None, float]] = {}


def _team_data(match: dict | None) -> dict:
    if not match:
        return {}
    for key in ("team1", "team2"):
        team = match.get(key) or {}
        try:
            if int(team.get("id") or 0) == TEAM_ID:
                return team
        except (TypeError, ValueError):
            pass
    for key in ("team1", "team2"):
        team = match.get(key) or {}
        if (team.get("name") or "").casefold() == DEFAULT_TEAM_NAME.casefold():
            return team
    return {}


def _team_name(match: dict | None, side: str | None = None) -> str:
    if side:
        value = (match or {}).get(side) or {}
    else:
        value = _team_data(match)
    return str(value.get("name") or DEFAULT_TEAM_NAME)


def _logo_url(value) -> str | None:
    if isinstance(value, dict):
        value = value.get("url") or value.get("src")
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    if value.startswith(("https://", "http://")):
        return value
    if value.startswith("/"):
        return SITE_URL + value
    if value.startswith("uploads/") or value.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif")):
        return f"{SITE_URL}/{value.lstrip('/')}"
    return None


def _team_logo(team: dict) -> str | None:
    for key in ("avatar", "logo", "logoUrl", "logoURL", "image", "icon", "badge"):
        url = _logo_url(team.get(key))
        if url:
            return url
    try:
        team_id = int(team.get("id") or TEAM_ID)
    except (TypeError, ValueError):
        team_id = TEAM_ID
    cached = _logo_cache.get(team_id)
    if cached and cached[1] > time.monotonic():
        return cached[0]
    url = None
    try:
        req = urllib.request.Request(
            f"{SITE_URL}/api/teams/{team_id}",
            headers={"Accept": "application/json", "User-Agent": "PINDOLZ-Bot/2.0"},
        )
        with urllib.request.urlopen(req, timeout=6) as response:
            data = json.loads(response.read().decode("utf-8", errors="replace"))
        for key in ("avatar", "logo", "logoUrl", "image"):
            url = _logo_url(data.get(key))
            if url:
                break
    except Exception:
        url = None
    _logo_cache[team_id] = (url, time.monotonic() + 600)
    return url


def add_team_branding(em: discord.Embed, team_name: str | None = None, team_id: int = TEAM_ID, team_data: dict | None = None) -> discord.Embed:
    team = team_data or {"id": team_id}
    name = str(team_name or team.get("name") or DEFAULT_TEAM_NAME)
    em.set_author(name=name, url=TEAM_URL, icon_url=_team_logo(team))
    em.set_footer(text=f"{name} · StarterLeague")
    return em


def _base(title: str, color: int, description: str | None = None, match: dict | None = None, team: dict | None = None) -> discord.Embed:
    team = team or _team_data(match)
    if not team and match:
        team = match.get("team1") or {}
    name = str(team.get("name") or DEFAULT_TEAM_NAME)
    em = discord.Embed(title=title, description=description, color=color, timestamp=datetime.now(TZ))
    return add_team_branding(em, team_name=name, team_data=team)


def _opponent(match: dict) -> str:
    first, second = match.get("team1") or {}, match.get("team2") or {}
    if _team_data(match) is first:
        return str(second.get("name") or "???")
    return str(first.get("name") or "???")


def _score(match: dict) -> str:
    score = match.get("score") or {}
    a, b = score.get("team1"), score.get("team2")
    return f"{a}:{b}" if a is not None and b is not None else "-:-"


def _match_dt(match: dict) -> datetime | None:
    date = match.get("matchDate")
    if not date:
        return None
    at = (match.get("matchTime") or "00:00:00")[:8]
    if len(at) == 5:
        at += ":00"
    try:
        return datetime.strptime(f"{date} {at}", "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
    except (TypeError, ValueError):
        return None


def _add_match_link(em: discord.Embed, match: dict | None = None) -> None:
    name = _team_name(match)
    links = [f"[Profil {name}]({TEAM_URL})"]
    if match and match.get("id"):
        links.append(f"[Szczegóły meczu]({SITE_URL}/match/{match['id']})")
    em.add_field(name="Linki", value=" · ".join(links), inline=False)


def upcoming_embed(matches: list[dict]) -> discord.Embed:
    first = matches[0] if matches else None
    title = f"Nadchodzące mecze {_team_name(first)}" if _team_data(first) else "Nadchodzący mecz"
    em = _base(title, 0xF59E0B, match=first)
    if not matches:
        em.description = "Brak zaplanowanych meczów."
        return em
    for match in matches[:8]:
        dt = _match_dt(match)
        when = f"<t:{int(dt.timestamp())}:F>" if dt else "nie ustalono terminu"
        em.add_field(name=when, value=f"**{_team_name(match, 'team1')}** vs **{_team_name(match, 'team2')}**\n{match.get('division') or ''}", inline=False)
    _add_match_link(em, first)
    return em


def history_embed(matches: list[dict], limit: int = 8) -> discord.Embed:
    first = matches[0] if matches else None
    em = _base(f"Ostatnie wyniki {_team_name(first)}", 0x3B82F6, match=first)
    if not matches:
        em.description = "Brak historii meczów."
        return em
    for match in matches[:limit]:
        winner = match.get("winnerTeamId")
        icon = "🟩" if winner == TEAM_ID else "🟥" if winner is not None else "⬜"
        em.add_field(name=f"{icon} {match.get('matchDate') or '?'} · {_score(match)}", value=f"**{_team_name(match, 'team1')}** vs **{_team_name(match, 'team2')}**\n{match.get('division') or ''}", inline=False)
    _add_match_link(em, first)
    return em


def prematch_embed(match: dict, minutes: int = 30) -> discord.Embed:
    name = _team_name(match)
    dt = _match_dt(match)
    start = f"<t:{int(dt.timestamp())}:R>" if dt else "nie ustalono terminu"
    title = f"Mecz {name} za około godzinę" if minutes >= 60 else f"Mecz {name} za około {minutes} minut"
    em = _base(f"⏰ {title}", 0xF59E0B, f"## {name} ⚔️ {_opponent(match)}\nStart {start}", match=match)
    em.add_field(name="Dywizja", value=match.get("division") or "—", inline=True)
    em.add_field(name="Format", value=f"Bo{match.get('bestOf') or '?'}", inline=True)
    _add_match_link(em, match)
    return em


def live_embed(match: dict) -> discord.Embed:
    tracked = bool(_team_data(match))
    name = _team_name(match) if tracked else "Mecz"
    teams = f"## {_team_name(match, 'team1')} vs {_team_name(match, 'team2')}"
    title = f"🔴 LIVE · {name} gra teraz" if tracked else "🔴 LIVE · Mecz na żywo"
    em = _base(title, 0xEF4444, teams, match=match)
    current = match.get("currentMap") or {}
    score = current.get("score") or {}
    em.add_field(name="Mapa", value=current.get("name") or "—", inline=True)
    em.add_field(name="Wynik mapy", value=f"**{score.get('team1', 0)}:{score.get('team2', 0)}**", inline=True)
    series = match.get("seriesScore") or {}
    if series.get("team1") is not None:
        em.add_field(name="Seria", value=f"**{series.get('team1', 0)}:{series.get('team2', 0)}**", inline=True)
    em.add_field(name="Dywizja", value=match.get("division") or "—", inline=False)
    _add_match_link(em, match)
    return em


def match_started_embed(match: dict) -> discord.Embed:
    tracked = bool(_team_data(match))
    name = _team_name(match) if tracked else "Mecz"
    title = f"🟢 Mecz {name} właśnie się zaczął" if tracked else "🟢 Mecz właśnie się zaczął"
    description = f"## {name} ⚔️ {_opponent(match)}" if tracked else f"## {_team_name(match, 'team1')} vs {_team_name(match, 'team2')}"
    em = _base(title, 0x22C55E, description, match=match)
    em.add_field(name="Dywizja", value=match.get("division") or "—", inline=True)
    em.add_field(name="Format", value=f"Bo{match.get('bestOf') or '?'}", inline=True)
    _add_match_link(em, match)
    return em


def result_embed(match: dict) -> discord.Embed:
    tracked = bool(_team_data(match))
    name = _team_name(match) if tracked else ""
    winner = match.get("winnerTeamId")
    try:
        won = int(winner) == TEAM_ID if winner is not None else None
    except (TypeError, ValueError):
        won = None
    title, color = ((f"🏆 Zwycięstwo {name}", 0x22C55E) if won else (f"💔 Porażka {name}", 0xEF4444) if won is False else (f"📊 Wynik meczu {name}", 0x8B5CF6)) if tracked else ("📊 Wynik meczu", 0x8B5CF6)
    em = _base(title, color, f"## {_team_name(match, 'team1')} **{_score(match)}** {_team_name(match, 'team2')}", match=match)
    em.add_field(name="Data", value=match.get("matchDate") or "—", inline=True)
    em.add_field(name="Dywizja", value=match.get("division") or "—", inline=True)
    _add_match_link(em, match)
    return em


def standings_embed(table: list[dict]) -> discord.Embed:
    target_row = next((row for row in table if int((row.get("team") or {}).get("id") or 0) == TEAM_ID), None)
    team = (target_row or {}).get("team") or {}
    name = str(team.get("name") or DEFAULT_TEAM_NAME)
    em = _base(f"🏆 Tabela ligi · {name}", 0x10B981, team=team)
    if not table:
        em.description = "Brak danych tabeli."
        return em
    lines = []
    for row in table[:20]:
        team = row.get("team") or {}
        team_name = team.get("name") or "?"
        marker = "▶ " if int(team.get("id") or 0) == TEAM_ID else ""
        lines.append(f"{marker}{row.get('rank', '?')}. **{team_name}** · {row.get('wins', 0)}-{row.get('losses', 0)} · {row.get('points', '—')} pkt")
    em.description = "\n".join(lines)
    return em

