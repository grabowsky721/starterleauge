"""Prosty bot PINDOLZ: mecze, ankiety dostępności i automatyczne aktualizacje."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import discord
import requests
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import db, embeds
from src.client import PINDOLZ_TEAM_ID, StarterLeagueClient

load_dotenv()
logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s %(message)s")
log = logging.getLogger("pindolz")
TZ = ZoneInfo("Europe/Warsaw")
TOKEN = os.getenv("DISCORD_BOT_TOKEN")
REPOSITORY = "grabowsky721/starterleauge"
TABLE_TIMES = [time(8, tzinfo=TZ), time(18, tzinfo=TZ), time(20, tzinfo=TZ), time(21, 30, tzinfo=TZ), time(23, tzinfo=TZ)]
CHANNEL_KEYS = {
    "ogólny": "main_channel_id",
    "live": "live_channel_id",
    "tabela": "table_channel_id",
    "ankiety": "poll_channel_id",
    "AREDL": "aredl_channel_id",
}


def match_datetime(match: dict) -> datetime | None:
    try:
        value = embeds._match_dt(match)
        if value and value.tzinfo is None:
            value = value.replace(tzinfo=TZ)
        return value
    except Exception:
        return None


def opponent(match: dict) -> str:
    return embeds._opponent(match)


def match_opponent_data(match: dict) -> dict:
    for side in ("team1", "team2"):
        team = match.get(side) or {}
        try:
            if int(team.get("id") or 0) != PINDOLZ_TEAM_ID:
                return team
        except (TypeError, ValueError):
            continue
    return {}


def map_names(match: dict) -> list[str]:
    values = match.get("maps") or match.get("mapScores") or match.get("playedMaps") or []
    names = []
    if isinstance(values, list):
        for item in values:
            name = item.get("name") or item.get("map") or item.get("mapName") if isinstance(item, dict) else item
            if isinstance(name, str) and name.strip():
                names.append(name.strip())
    return names


def config_int(key: str) -> int | None:
    return db.get_config_int(key)


def parse_json(key: str, fallback):
    try:
        return json.loads(db.get_config(key) or "")
    except (TypeError, ValueError):
        return fallback


def version() -> str:
    try:
        from pathlib import Path
        return (Path(__file__).resolve().parent.parent / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "unknown"


class AvailabilityButton(discord.ui.DynamicItem[discord.ui.Button], template=r"availability:(?P<mid>\d+):(?P<vote>yes|no|maybe)"):
    LABELS = {"yes": "Mogę grać", "no": "Nie mogę", "maybe": "Nie wiem"}
    STYLES = {"yes": discord.ButtonStyle.success, "no": discord.ButtonStyle.danger, "maybe": discord.ButtonStyle.secondary}

    def __init__(self, mid: int, vote: str):
        super().__init__(discord.ui.Button(label=self.LABELS[vote], style=self.STYLES[vote], custom_id=f"availability:{mid}:{vote}"))
        self.mid, self.vote = mid, vote

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /):
        return cls(int(match["mid"]), match["vote"])

    async def callback(self, interaction: discord.Interaction):
        info = parse_json(f"poll_info_{self.mid}", {})
        if info.get("ts") and datetime.now(TZ).timestamp() >= int(info["ts"]):
            await interaction.response.send_message("Ankieta zakończona — mecz już się rozpoczął.", ephemeral=True)
            return
        votes = parse_json(f"poll_votes_{self.mid}", {})
        uid = str(interaction.user.id)
        if votes.get(uid) == self.vote:
            votes.pop(uid, None)
        else:
            votes[uid] = self.vote
        db.set_config(f"poll_votes_{self.mid}", json.dumps(votes))
        await interaction.response.edit_message(embed=availability_embed(info, votes))


class AvailabilityView(discord.ui.View):
    def __init__(self, mid: int):
        super().__init__(timeout=None)
        for vote in ("yes", "no", "maybe"):
            self.add_item(AvailabilityButton(mid, vote))


class PollRoleSelect(discord.ui.RoleSelect):
    def __init__(self):
        super().__init__(placeholder="Wybierz role do oznaczania w ankietach", min_values=0, max_values=5)

    async def callback(self, interaction: discord.Interaction):
        self.view.role_ids = [role.id for role in self.values]
        await interaction.response.edit_message(embed=self.view.make_embed(), view=self.view)


class PollRoleView(discord.ui.View):
    def __init__(self, owner_id: int):
        super().__init__(timeout=300)
        self.owner_id = owner_id
        roles = parse_json("poll_role_ids", [])
        self.role_ids = [int(role_id) for role_id in roles] if isinstance(roles, list) else []
        self.add_item(PollRoleSelect())

    def make_embed(self):
        em = discord.Embed(title="Role do ankiet", description="Wybierz do 5 ról, które bot oznaczy przy publikacji nowej ankiety.", color=0x5865F2)
        em.add_field(name="Wybrane role", value=" ".join(f"<@&{rid}>" for rid in self.role_ids) or "Brak", inline=False)
        return em

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Tylko osoba, która otworzyła panel, może go zmieniać.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Zapisz", style=discord.ButtonStyle.success, row=1)
    async def save(self, interaction: discord.Interaction, button: discord.ui.Button):
        db.set_config("poll_role_ids", json.dumps(self.role_ids))
        await interaction.response.edit_message(embed=self.make_embed(), view=None)
        await interaction.followup.send("Zapisano role do oznaczania w ankietach.", ephemeral=True)

    @discord.ui.button(label="Wyczyść", style=discord.ButtonStyle.danger, row=1)
    async def clear(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.role_ids = []
        await interaction.response.edit_message(embed=self.make_embed(), view=self)


class TrainingPollButton(discord.ui.DynamicItem[discord.ui.Button], template=r"training:(?P<poll_id>\d+):(?P<index>\d+)"):
    def __init__(self, poll_id: str, index: int):
        poll = parse_json(f"training_poll_{poll_id}", {})
        options = poll.get("options") or []
        label = options[index] if 0 <= index < len(options) else "Termin treningu"
        super().__init__(discord.ui.Button(label=label[:80], style=discord.ButtonStyle.primary, custom_id=f"training:{poll_id}:{index}"))
        self.poll_id, self.index = poll_id, index

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /):
        return cls(match["poll_id"], int(match["index"]))

    async def callback(self, interaction: discord.Interaction):
        poll = parse_json(f"training_poll_{self.poll_id}", {})
        if not poll:
            await interaction.response.send_message("Ta ankieta już nie jest dostępna.", ephemeral=True)
            return
        votes = poll.setdefault("votes", {})
        if votes.get(str(interaction.user.id)) == self.index:
            votes.pop(str(interaction.user.id), None)
        else:
            votes[str(interaction.user.id)] = self.index
        db.set_config(f"training_poll_{self.poll_id}", json.dumps(poll, ensure_ascii=False))
        await interaction.response.edit_message(embed=training_poll_embed(poll), view=TrainingPollView(self.poll_id, poll["options"]))


class TrainingPollView(discord.ui.View):
    def __init__(self, poll_id: str, options: list[str]):
        super().__init__(timeout=None)
        for index, option in enumerate(options[:5]):
            self.add_item(TrainingPollButton(poll_id, index))


def training_poll_embed(poll: dict) -> discord.Embed:
    votes = poll.get("votes") or {}
    counts = [sum(value == idx for value in votes.values()) for idx in range(len(poll.get("options") or []))]
    em = discord.Embed(title="Ankieta terminu treningu", color=0x5865F2)
    em.description = "\n".join(f"**{idx + 1}.** {option} — **{counts[idx]}**" for idx, option in enumerate(poll.get("options") or []))
    return em


def availability_embed(info: dict, votes: dict) -> discord.Embed:
    counts = {key: sum(value == key for value in votes.values()) for key in ("yes", "no", "maybe")}
    when = f"<t:{int(info.get('ts') or 0)}:F>" if info.get("ts") else "termin nieustalony"
    team_name = info.get("team") or embeds.DEFAULT_TEAM_NAME
    em = discord.Embed(title=f"Ankieta dostępności · {team_name}", description=f"Mecz: **{team_name} vs {info.get('opp') or '?'}**\nTermin: {when}", color=0x5865F2)
    embeds.add_team_branding(em, team_name=team_name)
    em.add_field(name="Mogę grać", value=str(counts["yes"]), inline=True)
    em.add_field(name="Nie mogę", value=str(counts["no"]), inline=True)
    em.add_field(name="Nie wiem", value=str(counts["maybe"]), inline=True)
    return em


class ChannelSetupSelect(discord.ui.ChannelSelect):
    def __init__(self, label: str, key: str, row: int):
        super().__init__(placeholder=f"Kanał: {label}", channel_types=[discord.ChannelType.text], min_values=1, max_values=1, row=row)
        self.config_key = key

    async def callback(self, interaction: discord.Interaction):
        channel = self.values[0]
        db.set_config(self.config_key, str(channel.id))
        await interaction.response.send_message(f"Ustawiono kanał <#{channel.id}>.", ephemeral=True)


class SetupAllView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=600)
        for row, (label, key) in enumerate(CHANNEL_KEYS.items()):
            self.add_item(ChannelSetupSelect(label, key, row))


class PindolzBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        super().__init__(command_prefix="!", intents=intents)
        self.api = StarterLeagueClient()
        self.started_at = datetime.now(TZ)
        self.last_idle_check = 0.0
        self.api_failures = 0
        self.api_alerted = False
        self.last_commit = None
        self._guild_commands_cleaned: set[int] = set()
        self._follow_lock = asyncio.Lock()
        db.init_db()

    async def setup_hook(self):
        self.add_dynamic_items(AvailabilityButton)
        self.add_dynamic_items(TrainingPollButton)
        for loop in self.background_loops:
            loop.start()
        await self.tree.sync()

    async def _clear_legacy_guild_commands(self, guild: discord.Guild):
        if guild.id in self._guild_commands_cleaned:
            return
        try:
            # Remove old server-scoped copies; current commands are global.
            self.tree.clear_commands(guild=guild)
            removed = await self.tree.sync(guild=guild)
            self._guild_commands_cleaned.add(guild.id)
            log.info("Cleared %s legacy server commands in %s", len(removed), guild.id)
        except discord.HTTPException:
            log.exception("Could not clear server commands in %s", guild.id)

    async def on_ready(self):
        for guild in self.guilds:
            await self._clear_legacy_guild_commands(guild)

    async def on_guild_join(self, guild: discord.Guild):
        await self._clear_legacy_guild_commands(guild)

    @property
    def background_loops(self):
        return (
            self.table_update, self.prematch_check, self.live_check,
            self.scheduled_messages_loop, self.aredl_check, self.status_loop,
            self.poll_check, self.event_check, self.update_check, self.api_watch,
            self.loop_watchdog, self.cleanup_task,
            self.follow_watch,
        )

    async def channel(self, key: str):
        cid = config_int(key)
        if not cid:
            return None
        return self.get_channel(cid) or await self.fetch_channel(cid)

    async def send_main(self, *, content=None, embed=None, **kwargs):
        channel = await self.channel("main_channel_id")
        if channel:
            return await channel.send(content=content, embed=embed, **kwargs)
        return None

    async def fetch(self, method, *args):
        return await asyncio.to_thread(method, *args)

    async def before_ready(self):
        await self.wait_until_ready()

    @tasks.loop(time=TABLE_TIMES)
    async def table_update(self):
        channel = await self.channel("table_channel_id")
        if not channel:
            return
        table = await self.fetch(self.api.get_division_table)
        embed_obj = embeds.standings_embed(table)
        msg_id = config_int("table_message_id")
        if msg_id:
            try:
                msg = await channel.fetch_message(msg_id)
                await msg.edit(embed=embed_obj)
                return
            except discord.NotFound:
                pass
        msg = await channel.send(embed=embed_obj)
        db.set_config("table_message_id", str(msg.id))

    @table_update.before_loop
    async def before_table_update(self):
        await self.before_ready()

    @tasks.loop(minutes=1)
    async def prematch_check(self):
        upcoming = await self.fetch(self.api.get_pindolz_upcoming)
        now = datetime.now(TZ)
        for match in upcoming:
            mid, dt = match.get("id"), match_datetime(match)
            if not mid or not dt:
                continue
            minutes = (dt - now).total_seconds() / 60
            for threshold in (60, 30, 10):
                key = f"prematch_{threshold}_{mid}"
                if threshold - 1 < minutes <= threshold and not db.get_config(key):
                    await self.send_main(embed=embeds.prematch_embed(match, minutes=threshold))
                    db.set_config(key, "1")
        reminders = parse_json("dm_reminders", {})
        if isinstance(reminders, dict):
            for match in upcoming:
                mid, dt = match.get("id"), match_datetime(match)
                if not mid or not dt:
                    continue
                minutes = (dt - now).total_seconds() / 60
                for user_id, lead in reminders.items():
                    try:
                        user_id, lead = int(user_id), int(lead)
                    except (TypeError, ValueError):
                        continue
                    reminder_key = f"dm_reminded_{user_id}_{mid}_{lead}"
                    if db.get_config(reminder_key) or not (lead - 1 < minutes <= lead):
                        continue
                    try:
                        user = self.get_user(user_id) or await self.fetch_user(user_id)
                        await user.send(embed=embeds.prematch_embed(match, minutes=lead))
                        db.set_config(reminder_key, "1")
                    except discord.HTTPException as exc:
                        log.info("Could not send match reminder to %s: %s", user_id, exc)

    @prematch_check.before_loop
    async def before_prematch_check(self):
        await self.before_ready()

    @tasks.loop(seconds=5)
    async def live_check(self):
        live = await self.fetch(self.api.get_pindolz_live)
        now = asyncio.get_running_loop().time()
        if not live and now - self.last_idle_check < 40:
            return
        if not live:
            self.last_idle_check = now
        channel = await self.channel("live_channel_id") or await self.channel("main_channel_id")
        if not channel:
            return
        live = [match for match in live if self.api.is_pindolz_match(match)]
        live_ids = set()
        for match in live:
            mid = int(match["id"])
            live_ids.add(mid)
            embed_obj = embeds.live_embed(match)
            old = db.get_match(mid) or {}
            msg = None
            if old.get("msg_live_id") and old.get("msg_live_ch"):
                try:
                    msg = await (await self.fetch_channel(int(old["msg_live_ch"]))).fetch_message(int(old["msg_live_id"]))
                    await msg.edit(embed=embed_obj)
                except (discord.NotFound, discord.HTTPException):
                    msg = None
            if msg is None:
                msg = await channel.send(embed=embeds.match_started_embed(match))
            score = match.get("score") or {}
            db.upsert_match(mid, status="live", opponent=opponent(match), division=match.get("division"), msg_live_id=msg.id, msg_live_ch=channel.id, live_score_key=json.dumps(score, sort_keys=True))
        for old in db.get_live_matches():
            mid = int(old["match_id"])
            if mid in live_ids:
                continue
            history = await self.fetch(self.api.get_pindolz_history)
            match = next((item for item in history if int(item.get("id") or 0) == mid), None)
            if not match:
                continue
            await self.send_main(embed=embeds.result_embed(match))
            db.upsert_match(mid, status="finished", finished_at=datetime.now(TZ).isoformat())

    @live_check.before_loop
    async def before_live_check(self):
        await self.before_ready()

    @tasks.loop(seconds=30)
    async def scheduled_messages_loop(self):
        seq = config_int("sched_msg_seq") or 1
        now = datetime.now(TZ)
        for sid in range(max(1, seq - 100), seq):
            key = f"sched_msg_{sid}"
            item = parse_json(key, None)
            if not item or item.get("sent"):
                continue
            try:
                due = datetime.fromisoformat(item["at"])
                if due.tzinfo is None:
                    due = due.replace(tzinfo=TZ)
            except (KeyError, ValueError):
                continue
            if due <= now:
                channel_id = int(item.get("channel_id") or config_int("main_channel_id") or 0)
                target = self.get_channel(channel_id) if channel_id else None
                if target is None and channel_id:
                    try:
                        target = await self.fetch_channel(channel_id)
                    except discord.HTTPException:
                        target = None
                if target:
                    await target.send(item.get("text", ""))
                    item["sent"] = True
                    db.set_config(key, json.dumps(item, ensure_ascii=False))

    @scheduled_messages_loop.before_loop
    async def before_scheduled_messages(self):
        await self.before_ready()

    @tasks.loop(minutes=10)
    async def aredl_check(self):
        channel = await self.channel("aredl_channel_id")
        if not channel:
            return
        clan_id = os.getenv("AREDL_CLAN_ID", "1a3a76b0-dc51-4c2c-aeee-7b604fb979f5")
        try:
            response = await asyncio.to_thread(requests.get, f"https://api.aredl.net/v2/api/aredl/clan/{clan_id}", timeout=15)
            response.raise_for_status()
            data = response.json()
        except requests.RequestException as exc:
            log.warning("AREDL check failed: %s", exc)
            return
        state = {"rank": data.get("rank"), "records": len(data.get("records") or []), "members": data.get("members_points") or []}
        old = parse_json("aredl_snapshot", None)
        if old is not None and old != state:
            clan = data.get("clan") or {}
            role_id = config_int("aredl_role_id")
            content = f"<@&{role_id}>" if role_id else None
            allowed = discord.AllowedMentions(roles=bool(role_id), users=False, everyone=False)
            alert = discord.Embed(title=f"Aktualizacja AREDL · {clan.get('tag') or 'klan'}", description=f"Pozycja w rankingu: **{state['rank'] or '—'}**\nRecordy: **{state['records']}**", color=0x5865F2)
            await channel.send(content=content, embed=alert, allowed_mentions=allowed)
        db.set_config("aredl_snapshot", json.dumps(state, ensure_ascii=False))

    @aredl_check.before_loop
    async def before_aredl_check(self):
        await self.before_ready()

    @tasks.loop(minutes=5)
    async def poll_check(self):
        channel = await self.channel("poll_channel_id")
        if not channel:
            return
        upcoming = await self.fetch(self.api.get_pindolz_upcoming)
        history = await self.fetch(self.api.get_pindolz_history)
        for scheduled in upcoming:
            sid = str(scheduled.get("id") or "")
            if not sid:
                continue
            snapshot = {"date": scheduled.get("matchDate"), "time": scheduled.get("matchTime"), "opponent": opponent(scheduled), "division": scheduled.get("division")}
            key = f"match_snapshot_{sid}"
            previous = parse_json(key, None)
            if previous is None:
                db.set_config(key, json.dumps(snapshot, ensure_ascii=False))
            elif previous != snapshot:
                changes = []
                for field, label in (("date", "termin"), ("time", "godzina"), ("opponent", "przeciwnik"), ("division", "dywizja")):
                    if previous.get(field) != snapshot.get(field):
                        changes.append(f"{label}: `{previous.get(field) or '—'}` → `{snapshot.get(field) or '—'}`")
                if changes:
                    await self.send_main(content=f"🔄 Zmiana meczu PINDOLZ vs **{snapshot['opponent']}** (ID `{sid}`): " + " · ".join(changes))
                db.set_config(key, json.dumps(snapshot, ensure_ascii=False))
        active_ids = {str(item.get("id")) for item in upcoming}
        for previous_id in parse_json("tracked_upcoming_ids", []):
            if str(previous_id) in active_ids or db.get_config(f"match_removed_{previous_id}"):
                continue
            ended = next((item for item in history if str(item.get("id")) == str(previous_id)), None)
            if ended and (ended.get("status") or "").casefold() in {"cancelled", "canceled"}:
                await self.send_main(content=f"❌ Mecz PINDOLZ ID `{previous_id}` został odwołany.")
                db.set_config(f"match_removed_{previous_id}", "1")
        db.set_config("tracked_upcoming_ids", json.dumps(sorted(active_ids)))
        eligible = [(dt, match) for match in upcoming if (dt := match_datetime(match)) and dt > datetime.now(TZ) and match.get("matchDate") and match.get("matchTime")]
        if not eligible:
            return
        dt, match = min(eligible, key=lambda pair: pair[0])
        mid = int(match["id"])
        info = {"team": embeds._team_name(match), "opp": opponent(match), "ts": int(dt.timestamp()), "div": match.get("division"), "bo": match.get("bestOf")}
        message_key = f"poll_msg_{mid}"
        saved = db.get_config(message_key)
        if not saved:
            role_ids = parse_json("poll_role_ids", [])
            role_ids = [int(role_id) for role_id in role_ids] if isinstance(role_ids, list) else []
            content = " ".join(f"<@&{role_id}>" for role_id in role_ids) or None
            allowed = discord.AllowedMentions(roles=bool(role_ids), users=False, everyone=False)
            msg = await channel.send(content=content, embed=availability_embed(info, {}), view=AvailabilityView(mid), allowed_mentions=allowed)
            db.set_config(message_key, f"{channel.id}:{msg.id}")
            db.set_config(f"poll_info_{mid}", json.dumps(info))
            db.set_config(f"poll_votes_{mid}", "{}")
            return
        old_info = parse_json(f"poll_info_{mid}", {})
        try:
            channel_id, message_id = map(int, saved.split(":"))
            target = self.get_channel(channel_id) or await self.fetch_channel(channel_id)
            msg = await target.fetch_message(message_id)
            if old_info.get("ts") != info["ts"] or old_info.get("opp") != info["opp"] or old_info.get("team") != info["team"]:
                await msg.edit(embed=availability_embed(info, parse_json(f"poll_votes_{mid}", {})), view=AvailabilityView(mid))
                await target.send("Termin meczu został zmieniony. Zaktualizuj swoją dostępność w ankiecie.")
                db.set_config(f"poll_info_{mid}", json.dumps(info))
        except (discord.NotFound, discord.HTTPException, ValueError) as exc:
            log.info("Poll update skipped for match %s: %s", mid, exc)

    @poll_check.before_loop
    async def before_poll_check(self):
        await self.before_ready()

    @tasks.loop(minutes=5)
    async def event_check(self):
        main = await self.channel("main_channel_id")
        if not main:
            return
        upcoming = await self.fetch(self.api.get_pindolz_upcoming)
        eligible = [(dt, match) for match in upcoming if (dt := match_datetime(match)) and dt > datetime.now(TZ) and match.get("matchDate") and match.get("matchTime")]
        if not eligible:
            return
        dt, match = min(eligible, key=lambda pair: pair[0])
        mid = int(match["id"])
        guild = main.guild
        event_id = config_int(f"event_{mid}")
        if event_id:
            try:
                event = guild.get_scheduled_event(event_id) or await guild.fetch_scheduled_event(event_id)
                if event.status == discord.EventStatus.scheduled and abs(event.start_time.timestamp() - dt.timestamp()) > 30:
                    await event.edit(start_time=dt)
            except discord.NotFound:
                db.set_config(f"event_{mid}", None)
            return
        event = await guild.create_scheduled_event(name=f"PINDOLZ vs {opponent(match)}"[:100], start_time=dt, end_time=dt + timedelta(hours=2), description=f"{match.get('division') or ''} · Bo{match.get('bestOf') or '?'}\nWyniki na żywo na Discordzie.", location="StarterLeague · online", entity_type=discord.EntityType.external, privacy_level=discord.PrivacyLevel.guild_only)
        db.set_config(f"event_{mid}", str(event.id))

    @event_check.before_loop
    async def before_event_check(self):
        await self.before_ready()

    @tasks.loop(seconds=30)
    async def status_loop(self):
        live = await self.fetch(self.api.get_pindolz_live)
        if live:
            activity = discord.Game(f"{embeds._team_name(live[0])} LIVE · vs {opponent(live[0])}")
        else:
            upcoming = await self.fetch(self.api.get_pindolz_upcoming)
            dt = match_datetime(upcoming[0]) if upcoming else None
            activity = discord.Game(f"mecz za {max(0, int((dt - datetime.now(TZ)).total_seconds() // 3600))} h" if dt else "StarterLeague")
        await self.change_presence(status=discord.Status.online, activity=activity)

    @status_loop.before_loop
    async def before_status_loop(self):
        await self.before_ready()

    @tasks.loop(minutes=15)
    async def update_check(self):
        try:
            response = await asyncio.to_thread(requests.get, f"https://api.github.com/repos/{REPOSITORY}/commits/main", timeout=12)
            response.raise_for_status()
            sha = response.json().get("sha")
        except requests.RequestException as exc:
            log.info("GitHub check failed: %s", exc)
            return
        previous = db.get_config("github_commit")
        if previous and sha and previous != sha:
            await self.send_main(content=f"🆕 W repozytorium pojawiła się aktualizacja: https://github.com/{REPOSITORY}/commit/{sha}")
        if sha:
            db.set_config("github_commit", sha)

    @update_check.before_loop
    async def before_update_check(self):
        await self.before_ready()

    @tasks.loop(minutes=2)
    async def api_watch(self):
        try:
            await self.fetch(self.api.get_live_raw)
            self.api_failures = 0
            if self.api_alerted:
                await self.send_main(content="✅ StarterLeague API odpowiada ponownie.")
                self.api_alerted = False
        except Exception as exc:
            self.api_failures += 1
            if self.api_failures >= 2 and not self.api_alerted:
                await self.send_main(content=f"⚠️ Problem z API StarterLeague: `{type(exc).__name__}`. Sprawdzę ponownie.")
                self.api_alerted = True

    @api_watch.before_loop
    async def before_api_watch(self):
        await self.before_ready()

    @tasks.loop(minutes=5)
    async def loop_watchdog(self):
        for loop in self.background_loops:
            if loop is self.loop_watchdog:
                continue
            if not loop.is_running():
                log.warning("Restart pętli %s", loop.coro.__name__)
                loop.start()

    @loop_watchdog.before_loop
    async def before_loop_watchdog(self):
        await self.before_ready()

    @tasks.loop(time=time(4, tzinfo=TZ))
    async def cleanup_task(self):
        removed = db.cleanup_old(days=30)
        db.cleanup_config(("prematch_60_", "prematch_30_", "prematch_10_", "poll_votes_", "poll_info_", "poll_msg_", "event_"), days=60)
        log.info("Cleanup: usunięto %s starych meczów", removed)

    @cleanup_task.before_loop
    async def before_cleanup_task(self):
        await self.before_ready()

    @tasks.loop(seconds=60)
    async def follow_watch(self):
        async with self._follow_lock:
            follows = parse_json("follows", [])
            if not isinstance(follows, list) or not follows:
                return
            try:
                live_data, upcoming, history = await asyncio.gather(
                    self.fetch(self.api.get_live_raw),
                    self.fetch(self.api._fetch_all_pages, "/matches/upcoming"),
                    self.fetch(self.api._fetch_all_pages, "/matches/history"),
                )
            except Exception as exc:
                log.info("Follow API check failed: %s", exc)
                return
            live = live_data.get("items") or []
            all_matches = {str(m.get("id")): m for m in [*live, *upcoming, *history] if m.get("id") is not None}
            now = datetime.now(TZ).timestamp()
            remaining = []
            for follow in follows:
                if not isinstance(follow, dict):
                    continue
                if follow.get("until_ts") and now >= float(follow["until_ts"]):
                    await self._finish_follow(follow, "Czas obserwowania minął.")
                    continue
                kind = follow.get("kind")
                target_id = str(follow.get("target_id") or "")
                if kind == "match":
                    match = all_matches.get(target_id)
                    if not match:
                        remaining.append(follow)
                        continue
                    matches = [match]
                    done = match in history or str(match.get("status", "")).casefold() in {"finished", "completed", "cancelled"}
                elif kind == "team":
                    matches = [m for m in all_matches.values() if any(str((m.get(side) or {}).get("id")) == target_id for side in ("team1", "team2"))]
                    end_match_id = follow.get("end_match_id")
                    end_match = all_matches.get(str(end_match_id)) if end_match_id else None
                    done = bool(end_match and (end_match in history or str(end_match.get("status", "")).casefold() in {"finished", "completed", "cancelled"}))
                else:
                    continue
                seen = follow.setdefault("seen", {})
                for match in matches:
                    mid = str(match.get("id"))
                    score = match.get("score") or {}
                    current = match.get("currentMap") or {}
                    fingerprint = json.dumps({"status": match.get("status"), "date": match.get("matchDate"), "time": match.get("matchTime"), "score": score, "map": current.get("name"), "map_score": current.get("score"), "winner": match.get("winnerTeamId")}, sort_keys=True)
                    if seen.get(mid) == fingerprint:
                        continue
                    if mid in seen:
                        try:
                            user = self.get_user(int(follow["user_id"])) or await self.fetch_user(int(follow["user_id"]))
                            card = embeds.result_embed(match) if match in history else embeds.live_embed(match) if match in live else embeds.upcoming_embed([match])
                            await user.send(embed=card)
                        except (discord.HTTPException, KeyError, ValueError) as exc:
                            log.info("Could not notify follow user: %s", exc)
                    seen[mid] = fingerprint
                if done:
                    await self._finish_follow(follow, "Mecz kończący obserwowanie zakończył się.")
                    continue
                remaining.append(follow)
            db.set_config("follows", json.dumps(remaining, ensure_ascii=False))

    async def _finish_follow(self, follow: dict, reason: str):
        try:
            user = self.get_user(int(follow["user_id"])) or await self.fetch_user(int(follow["user_id"]))
            await user.send(f"Obserwowanie `{follow.get('kind')}` ID `{follow.get('target_id')}` zakończone. {reason}")
        except (discord.HTTPException, KeyError, ValueError):
            pass

    @follow_watch.before_loop
    async def before_follow_watch(self):
        await self.before_ready()


bot = PindolzBot()


@bot.tree.command(name="setup-all", description="Ustaw kanały bota")
async def setup_all(interaction: discord.Interaction):
    if not interaction.guild or interaction.user.id != interaction.guild.owner_id:
        await interaction.response.send_message("Tylko właściciel serwera może konfigurować bota.", ephemeral=True)
        return
    await interaction.response.send_message("Wybierz kanały dla poszczególnych funkcji:", view=SetupAllView(), ephemeral=True)


def setup_owner(interaction: discord.Interaction) -> bool:
    return bool(interaction.guild and interaction.user.id == interaction.guild.owner_id)


async def set_channel_command(interaction: discord.Interaction, config_key: str, channel: discord.TextChannel, title: str):
    if not setup_owner(interaction):
        await interaction.response.send_message("Tylko właściciel serwera może konfigurować bota.", ephemeral=True)
        return
    db.set_config(config_key, str(channel.id))
    await interaction.response.send_message(f"{title}: ustawiono {channel.mention}.", ephemeral=True)


@bot.tree.command(name="setup", description="Ustaw kanał główny bota")
async def setup_main(interaction: discord.Interaction, kanal: discord.TextChannel):
    await set_channel_command(interaction, "main_channel_id", kanal, "Kanał główny")


@bot.tree.command(name="setup-live", description="Ustaw kanał powiadomień LIVE")
async def setup_live(interaction: discord.Interaction, kanal: discord.TextChannel):
    await set_channel_command(interaction, "live_channel_id", kanal, "Kanał LIVE")


@bot.tree.command(name="setup-tabela", description="Ustaw kanał tabeli ligi")
async def setup_table(interaction: discord.Interaction, kanal: discord.TextChannel):
    await set_channel_command(interaction, "table_channel_id", kanal, "Kanał tabeli")


@bot.tree.command(name="setup-ankiety", description="Ustaw kanał ankiet dostępności")
async def setup_polls(interaction: discord.Interaction, kanal: discord.TextChannel):
    await set_channel_command(interaction, "poll_channel_id", kanal, "Kanał ankiet")


@bot.tree.command(name="setup-rola-sklad", description="Ustaw rolę składu")
async def setup_lineup_role(interaction: discord.Interaction, rola: discord.Role | None = None):
    if not setup_owner(interaction):
        await interaction.response.send_message("Tylko właściciel serwera może konfigurować bota.", ephemeral=True)
        return
    db.set_config("active_lineup_role_id", str(rola.id) if rola else None)
    await interaction.response.send_message(f"Rola składu: {rola.mention if rola else 'wyłączona'}.", ephemeral=True)


@bot.tree.command(name="setup-kapitan", description="Ustaw rolę uprawnioną do panelu kapitana")
async def setup_captain_role(interaction: discord.Interaction, rola: discord.Role):
    if not setup_owner(interaction):
        await interaction.response.send_message("Tylko właściciel serwera może ustawić rolę kapitana.", ephemeral=True)
        return
    db.set_config("captain_role_id", str(rola.id))
    await interaction.response.send_message(f"Rola panelu kapitana: {rola.mention}.", ephemeral=True)


@bot.tree.command(name="ankieta-role", description="Wybierz role oznaczane przy nowych ankietach dostępności")
async def poll_roles_command(interaction: discord.Interaction):
    if not setup_owner(interaction):
        await interaction.response.send_message("Tylko właściciel serwera może konfigurować role ankiet.", ephemeral=True)
        return
    view = PollRoleView(interaction.user.id)
    await interaction.response.send_message(embed=view.make_embed(), view=view, ephemeral=True)


@bot.tree.command(name="setup-ogloszenia", description="Ustaw kanał ogłoszeń")
async def setup_announcements(interaction: discord.Interaction, kanal: discord.TextChannel):
    await set_channel_command(interaction, "announce_channel_id", kanal, "Kanał ogłoszeń")


@bot.tree.command(name="setup-aredl", description="Ustaw kanał i opcjonalną rolę alertów AREDL")
async def setup_aredl(interaction: discord.Interaction, kanal: discord.TextChannel, rola: discord.Role | None = None):
    if not setup_owner(interaction):
        await interaction.response.send_message("Tylko właściciel serwera może konfigurować bota.", ephemeral=True)
        return
    db.set_config("aredl_channel_id", str(kanal.id))
    db.set_config("aredl_role_id", str(rola.id) if rola else None)
    await interaction.response.send_message(f"Alerty AREDL: {kanal.mention} · rola: {rola.mention if rola else 'brak'}.", ephemeral=True)


@bot.tree.command(name="pomoc", description="Lista najważniejszych funkcji bota")
async def help_command(interaction: discord.Interaction):
    em = discord.Embed(title="Pomoc · Bot Discorda", description="Powiadomienia o meczach, ankiety dostępności, wydarzenia Discord, tabela, AREDL i zaplanowane wiadomości.", color=0x5865F2)
    embeds.add_team_branding(em)
    em.add_field(name="Komendy", value="`/pindolz`, `/nadchodzace`, `/wyniki` — mecze\n`/przeciwnik`, `/mapy` — statystyki\n`/trening-ankieta` — wybór terminu treningu\n`/przypomnij` — prywatne przypomnienie\n`/panel-kapitana` — ankieta i najbliższy mecz\n`/setup-all` i `/setup*` — konfiguracja\n`/status` — stan bota i API\n`/zaplanuj` — zaplanuj wiadomość\n`/follow` — obserwuj mecz lub drużynę", inline=False)
    await interaction.response.send_message(embed=em, ephemeral=True)


@bot.tree.command(name="status", description="Status bota, API i kanałów")
async def status_command(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    try:
        await asyncio.to_thread(bot.api.get_live_raw)
        api_status = "✅ działa"
    except Exception:
        api_status = "⚠️ brak odpowiedzi"
    lines = [f"API StarterLeague: {api_status}", f"Wersja: {version()}", f"Uptime: {datetime.now(TZ) - bot.started_at}"]
    lines.extend(f"{label}: {'ustawiony' if config_int(key) else 'brak'}" for label, key in CHANNEL_KEYS.items())
    await interaction.followup.send("\n".join(lines), ephemeral=True)


@bot.tree.command(name="nadchodzace", description="Pokaż nadchodzące mecze PINDOLZ")
async def upcoming_command(interaction: discord.Interaction):
    await interaction.response.defer()
    try:
        matches = await bot.fetch(bot.api.get_pindolz_upcoming)
    except Exception as exc:
        await interaction.followup.send(f"Nie udało się pobrać nadchodzących meczów: `{type(exc).__name__}`.", ephemeral=True)
        return
    await interaction.followup.send(embed=embeds.upcoming_embed(matches))


@bot.tree.command(name="wyniki", description="Pokaż ostatnie wyniki PINDOLZ")
async def results_command(interaction: discord.Interaction):
    await interaction.response.defer()
    try:
        matches = await bot.fetch(bot.api.get_pindolz_history)
    except Exception as exc:
        await interaction.followup.send(f"Nie udało się pobrać wyników: `{type(exc).__name__}`.", ephemeral=True)
        return
    await interaction.followup.send(embed=embeds.history_embed(matches))


@bot.tree.command(name="pindolz", description="Pokaż nadchodzące mecze i ostatnie wyniki")
async def pindolz_command(interaction: discord.Interaction):
    await interaction.response.defer()
    try:
        upcoming, history = await asyncio.gather(
            bot.fetch(bot.api.get_pindolz_upcoming),
            bot.fetch(bot.api.get_pindolz_history),
        )
    except Exception as exc:
        await interaction.followup.send(f"Nie udało się pobrać danych meczów: `{type(exc).__name__}`.", ephemeral=True)
        return
    await interaction.followup.send(embeds=[embeds.upcoming_embed(upcoming), embeds.history_embed(history)])


@bot.tree.command(name="zaplanuj", description="Zaplanuj wiadomość na wybrany kanał")
@app_commands.describe(termin="Data i godzina, np. 2026-12-20 18:30", tresc="Treść wiadomości")
async def schedule_message(interaction: discord.Interaction, termin: str, tresc: str):
    if not interaction.guild or interaction.user.id != interaction.guild.owner_id:
        await interaction.response.send_message("Tylko właściciel serwera może planować wiadomości.", ephemeral=True)
        return
    try:
        due = datetime.fromisoformat(termin.replace(" ", "T"))
        if due.tzinfo is None:
            due = due.replace(tzinfo=TZ)
    except ValueError:
        await interaction.response.send_message("Podaj termin w formacie `RRRR-MM-DD GG:MM`.", ephemeral=True)
        return
    if due <= datetime.now(TZ):
        await interaction.response.send_message("Termin musi być w przyszłości.", ephemeral=True)
        return
    channel_id = config_int("main_channel_id")
    if not channel_id:
        await interaction.response.send_message("Najpierw ustaw kanał ogólny przez `/setup-all`.", ephemeral=True)
        return
    seq = config_int("sched_msg_seq") or 1
    db.set_config(f"sched_msg_{seq}", json.dumps({"at": due.isoformat(), "text": tresc, "channel_id": channel_id}, ensure_ascii=False))
    db.set_config("sched_msg_seq", str(seq + 1))
    await interaction.response.send_message(f"Wiadomość zaplanowana na <t:{int(due.timestamp())}:F>.", ephemeral=True)


@bot.tree.command(name="przypomnij", description="Włącz prywatne przypomnienie o meczu")
@app_commands.describe(minuty="Ile minut przed meczem wysłać DM; 0 wyłącza przypomnienie")
async def match_reminder_command(interaction: discord.Interaction, minuty: app_commands.Range[int, 0, 1440]):
    reminders = parse_json("dm_reminders", {})
    if not isinstance(reminders, dict):
        reminders = {}
    if minuty == 0:
        reminders.pop(str(interaction.user.id), None)
        db.set_config("dm_reminders", json.dumps(reminders))
        await interaction.response.send_message("Prywatne przypomnienia o meczach wyłączone.", ephemeral=True)
        return
    reminders[str(interaction.user.id)] = minuty
    db.set_config("dm_reminders", json.dumps(reminders))
    await interaction.response.send_message(f"Wyślę Ci prywatną wiadomość {minuty} min przed każdym zaplanowanym meczem PINDOLZ. Upewnij się, że możesz odbierać DM-y od bota.", ephemeral=True)


@bot.tree.command(name="przeciwnik", description="Bilans i historię meczów z przeciwnikiem")
@app_commands.describe(druzyna="Nazwa obecnego lub dawnego przeciwnika")
async def opponent_stats_command(interaction: discord.Interaction, druzyna: str):
    await interaction.response.defer(ephemeral=True)
    try:
        history = await bot.fetch(bot.api.get_pindolz_history)
    except Exception as exc:
        await interaction.followup.send(f"Nie udało się pobrać historii: `{type(exc).__name__}`.", ephemeral=True)
        return
    matches = [m for m in history if opponent(m).casefold() == druzyna.strip().casefold()]
    if not matches:
        await interaction.followup.send(f"Nie znaleziono meczów z drużyną **{druzyna}**.", ephemeral=True)
        return
    wins = losses = draws = 0
    for match in matches:
        winner = match.get("winnerTeamId")
        try:
            winner = int(winner) if winner is not None else None
        except (TypeError, ValueError):
            winner = None
        wins += winner == PINDOLZ_TEAM_ID
        losses += winner not in (None, PINDOLZ_TEAM_ID)
        draws += winner is None
    em = discord.Embed(title=f"PINDOLZ vs {opponent(matches[0])}", description=f"Mecze: **{len(matches)}** · Wygrane: **{wins}** · Przegrane: **{losses}** · Nierozstrzygnięte: **{draws}**", color=0x5865F2)
    em.add_field(name="Ostatnie spotkania", value="\n".join(f"{m.get('matchDate') or '—'} · {embeds._score(m)}" for m in matches[:10]), inline=False)
    await interaction.followup.send(embed=em, ephemeral=True)


@bot.tree.command(name="mapy", description="Statystyki map PINDOLZ z dostępnej historii")
async def map_stats_command(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    try:
        history = await bot.fetch(bot.api.get_pindolz_history)
    except Exception as exc:
        await interaction.followup.send(f"Nie udało się pobrać historii: `{type(exc).__name__}`.", ephemeral=True)
        return
    stats: dict[str, int] = {}
    for match in history:
        for name in set(map_names(match)):
            stats[name] = stats.get(name, 0) + 1
    if not stats:
        await interaction.followup.send("API historii nie udostępnia nazw map dla zakończonych meczów.", ephemeral=True)
        return
    em = discord.Embed(title="Mapy PINDOLZ", description="\n".join(f"**{name}** — {count} meczów" for name, count in sorted(stats.items(), key=lambda item: (-item[1], item[0]))), color=0x5865F2)
    await interaction.followup.send(embed=em, ephemeral=True)


@bot.tree.command(name="trening-ankieta", description="Opublikuj ankietę na termin treningu")
@app_commands.describe(terminy="2–5 terminów rozdzielonych średnikiem, np. 2026-12-22 18:00; 2026-12-23 19:00")
async def training_poll_command(interaction: discord.Interaction, terminy: str):
    if not interaction.guild or not (interaction.user.guild_permissions.manage_events or setup_owner(interaction)):
        await interaction.response.send_message("Tylko właściciel lub osoba z uprawnieniem Zarządzanie wydarzeniami może tworzyć ankiety treningu.", ephemeral=True)
        return
    options = [item.strip() for item in terminy.split(";") if item.strip()]
    if not 2 <= len(options) <= 5 or any(len(item) > 80 for item in options):
        await interaction.response.send_message("Podaj od 2 do 5 terminów, rozdzielając je średnikiem.", ephemeral=True)
        return
    channel = await bot.channel("poll_channel_id")
    if not channel:
        await interaction.response.send_message("Najpierw ustaw kanał ankiet przez `/setup-ankiety`.", ephemeral=True)
        return
    poll_id = str(interaction.id)
    poll = {"options": options, "votes": {}, "creator": interaction.user.id}
    db.set_config(f"training_poll_{poll_id}", json.dumps(poll, ensure_ascii=False))
    msg = await channel.send(embed=training_poll_embed(poll), view=TrainingPollView(poll_id, options))
    db.set_config(f"training_poll_message_{poll_id}", f"{channel.id}:{msg.id}")
    await interaction.response.send_message(f"Ankieta treningu opublikowana na {channel.mention}.", ephemeral=True)


@bot.tree.command(name="panel-kapitana", description="Podgląd ankiety i najbliższego meczu")
async def captain_panel_command(interaction: discord.Interaction):
    role_id = config_int("captain_role_id")
    member = interaction.user
    allowed = setup_owner(interaction) or (role_id and any(role.id == role_id for role in getattr(member, "roles", [])))
    if not allowed:
        await interaction.response.send_message("Panel dostępny dla właściciela i roli kapitana ustawionej przez `/setup-kapitan`.", ephemeral=True)
        return
    upcoming = await bot.fetch(bot.api.get_pindolz_upcoming)
    upcoming = sorted((m for m in upcoming if match_datetime(m)), key=match_datetime)
    if not upcoming:
        await interaction.response.send_message("Brak zaplanowanych meczów PINDOLZ.", ephemeral=True)
        return
    match = upcoming[0]
    mid = int(match["id"])
    votes = parse_json(f"poll_votes_{mid}", {})
    counts = {key: sum(value == key for value in votes.values()) for key in ("yes", "no", "maybe")} if isinstance(votes, dict) else {}
    em = discord.Embed(title="Panel kapitana", description=f"Najbliższy mecz: **PINDOLZ vs {opponent(match)}**\nTermin: {match.get('matchDate') or '—'} {match.get('matchTime') or ''}", color=0x5865F2)
    em.add_field(name="Ankieta dostępności", value=f"Mogę: {counts.get('yes', 0)} · Nie mogę: {counts.get('no', 0)} · Nie wiem: {counts.get('maybe', 0)}", inline=False)
    await interaction.response.send_message(embed=em, ephemeral=True)


@bot.tree.command(name="follow", description="Obserwuj mecze drużyny albo jeden mecz")
@app_commands.describe(
    typ="Co obserwować: jeden mecz albo drużynę",
    id="ID meczu lub ID drużyny w StarterLeague",
    godziny="Zakończ obserwowanie po tylu godzinach",
    end_match_id="Dla drużyny: zakończ po zakończeniu tego meczu",
)
@app_commands.choices(typ=[app_commands.Choice(name="Mecz", value="match"), app_commands.Choice(name="Drużyna", value="team")])
async def follow_command(
    interaction: discord.Interaction,
    typ: app_commands.Choice[str],
    id: app_commands.Range[int, 1, 2_147_483_647],
    godziny: app_commands.Range[int, 1, 720] | None = None,
    end_match_id: app_commands.Range[int, 1, 2_147_483_647] | None = None,
):
    kind = typ.value
    if kind == "match" and end_match_id is not None:
        await interaction.response.send_message("`end_match_id` służy do obserwowania drużyny. Mecz kończy obserwowanie automatycznie.", ephemeral=True)
        return
    if kind == "team" and godziny is None and end_match_id is None:
        await interaction.response.send_message("Dla drużyny podaj `godziny` albo `end_match_id`.", ephemeral=True)
        return
    follows = parse_json("follows", [])
    if not isinstance(follows, list):
        follows = []
    duplicate = next((f for f in follows if f.get("user_id") == interaction.user.id and f.get("kind") == kind and str(f.get("target_id")) == str(id)), None)
    if duplicate:
        await interaction.response.send_message("Już obserwujesz ten cel. Poczekaj na powiadomienia albo wygaśnięcie obserwowania.", ephemeral=True)
        return
    entry = {
        "user_id": interaction.user.id,
        "kind": kind,
        "target_id": id,
        "end_match_id": end_match_id,
        "until_ts": datetime.now(TZ).timestamp() + int(godziny) * 3600 if godziny is not None else None,
        "seen": {},
    }
    follows.append(entry)
    db.set_config("follows", json.dumps(follows, ensure_ascii=False))
    if kind == "match":
        ending = f"do zakończenia meczu lub przez {godziny} godz." if godziny else "do zakończenia meczu"
        target = f"meczu ID `{id}`"
    else:
        ending = f"przez {godziny} godz." if godziny else f"do zakończenia meczu ID `{end_match_id}`"
        if godziny and end_match_id:
            ending += f" albo do zakończenia meczu ID `{end_match_id}`"
        target = f"drużyny ID `{id}`"
    await interaction.response.send_message(f"Obserwujesz {target} — {ending}. Powiadomienia wyślę w DM.", ephemeral=True)


if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("Brak zmiennej DISCORD_BOT_TOKEN")
    bot.run(TOKEN)

