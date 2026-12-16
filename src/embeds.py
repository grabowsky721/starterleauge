"""Karty Discord używane przez uproszczone funkcje meczowe bota."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import discord

TZ = ZoneInfo("Europe/Warsaw")
TEAM_ID = 869
TEAM_URL = "https://starterleague.pl/team/869"
SITE_URL = "https://starterleague.pl"


def _base(title: str, color: int, description: str | None = None) -> discord.Embed:
    em = discord.Embed(title=title, description=description, color=color, timestamp=datetime.now(TZ))
    em.set_author(name="PINDOLZ", url=TEAM_URL)
    em.set_footer(text="PINDOLZ · StarterLeague")
    return em


def _team_name(match: dict, side: str) -> str:
    return str((match.get(side) or {}).get("name") or "—")


def _opponent(match: dict) -> str:
    first, second = match.get("team1") or {}, match.get("team2") or {}
    if first.get("id") == TEAM_ID or (first.get("name") or "").upper() == "PINDOLZ":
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
    links = [f"[Profil PINDOLZ]({TEAM_URL})"]
    if match and match.get("id"):
        links.append(f"[Szczegóły meczu]({SITE_URL}/match/{match['id']})")
    em.add_field(name="Linki", value=" · ".join(links), inline=False)


def upcoming_embed(matches: list[dict]) -> discord.Embed:
    em = _base("Nadchodzące mecze PINDOLZ", 0xF59E0B)
    if not matches:
        em.description = "Brak zaplanowanych meczów."
        return em
    for match in matches[:8]:
        dt = _match_dt(match)
        when = f"<t:{int(dt.timestamp())}:F>" if dt else "nie ustalono terminu"
        em.add_field(name=when, value=f"**{_team_name(match, 'team1')}** vs **{_team_name(match, 'team2')}**\n{match.get('division') or ''}", inline=False)
    _add_match_link(em)
    return em


def history_embed(matches: list[dict], limit: int = 8) -> discord.Embed:
    em = _base("Ostatnie wyniki PINDOLZ", 0x3B82F6)
    if not matches:
        em.description = "Brak historii meczów."
        return em
    for match in matches[:limit]:
        winner = match.get("winnerTeamId")
        icon = "🟩" if winner == TEAM_ID else "🟥" if winner is not None else "⬜"
        em.add_field(name=f"{icon} {match.get('matchDate') or '?'} · {_score(match)}", value=f"**{_team_name(match, 'team1')}** vs **{_team_name(match, 'team2')}**\n{match.get('division') or ''}", inline=False)
    _add_match_link(em)
    return em


def prematch_embed(match: dict, minutes: int = 30) -> discord.Embed:
    dt = _match_dt(match)
    start = f"<t:{int(dt.timestamp())}:R>" if dt else "nie ustalono terminu"
    title = "Mecz PINDOLZ za około godzinę" if minutes >= 60 else f"Mecz PINDOLZ za około {minutes} minut"
    em = _base(f"⏰ {title}", 0xF59E0B, f"## PINDOLZ ⚔️ {_opponent(match)}\nStart {start}")
    em.add_field(name="Dywizja", value=match.get("division") or "—", inline=True)
    em.add_field(name="Format", value=f"Bo{match.get('bestOf') or '?'}", inline=True)
    _add_match_link(em, match)
    return em


def live_embed(match: dict) -> discord.Embed:
    teams = f"## {_team_name(match, 'team1')} vs {_team_name(match, 'team2')}"
    em = _base("🔴 LIVE · PINDOLZ gra teraz", 0xEF4444, teams)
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
    em = _base("🟢 Mecz PINDOLZ właśnie się zaczął", 0x22C55E, f"## PINDOLZ ⚔️ {_opponent(match)}")
    em.add_field(name="Dywizja", value=match.get("division") or "—", inline=True)
    em.add_field(name="Format", value=f"Bo{match.get('bestOf') or '?'}", inline=True)
    _add_match_link(em, match)
    return em


def result_embed(match: dict) -> discord.Embed:
    winner = match.get("winnerTeamId")
    won = winner == TEAM_ID if winner is not None else None
    title, color = ("🏆 Zwycięstwo PINDOLZ", 0x22C55E) if won else ("💔 Porażka PINDOLZ", 0xEF4444) if won is False else ("📊 Wynik meczu PINDOLZ", 0x8B5CF6)
    em = _base(title, color, f"## {_team_name(match, 'team1')} **{_score(match)}** {_team_name(match, 'team2')}")
    em.add_field(name="Data", value=match.get("matchDate") or "—", inline=True)
    em.add_field(name="Dywizja", value=match.get("division") or "—", inline=True)
    _add_match_link(em, match)
    return em


def standings_embed(table: list[dict]) -> discord.Embed:
    em = _base("🏆 Tabela ligi PINDOLZ", 0x10B981)
    if not table:
        em.description = "Brak danych tabeli."
        return em
    lines = []
    for row in table[:20]:
        team = (row.get("team") or {}).get("name") or "?"
        marker = "▶ " if team.upper() == "PINDOLZ" else ""
        lines.append(f"{marker}{row.get('rank', '?')}. **{team}** · {row.get('wins', 0)}-{row.get('losses', 0)} · {row.get('points', '—')} pkt")
    em.description = "\n".join(lines)
    return em

