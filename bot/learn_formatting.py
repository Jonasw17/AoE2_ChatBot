"""Embeds for the learning commands: ?vs, ?matchup, ?map, ?analyze, ?quiz, ?lastgame."""
import math

import discord

from bot.formatting import civ_color, civ_type_line, cost_str, unit_style
from manager.gameplan import plural
from manager.insights import UNIT_TYPE_TECHS
from manager.maps import STYLE_LABELS, WATER_LABELS, MapSources, fit_verdict, map_key
from manager.quiz import CATEGORIES, INTERVALS, LETTERS
from manager.replays.analysis import clock

GREEN, RED, QUIZ_COLOR = 0x2ECC71, 0xE74C3C, 0x9B59B6


def _label(stats):
    return f"{stats['name']} ({stats['civ']})" if stats.get('civ') else stats['name']


def _seconds(value):
    if not math.isfinite(value):
        return '∞'
    return f"{value:.1f}s" if value < 60 else f"{int(value // 60)}m {int(value % 60):02d}s"


def _side_text(attacker, defender, kill):
    armor = attacker['armor']
    lines = []
    if kill['damage'] <= 0:
        lines.append("Can't damage it")
    else:
        lines.append(f"Deals **{kill['damage']:g}** per hit")
        hits = f"**{kill['hits']}** hits to kill"
        if attacker['accuracy'] < 1:
            hits += f" (~{kill['expected_hits']:.1f} with {attacker['accuracy']:.0%} accuracy)"
        lines.append(hits)
        lines.append(f"Kills it in ~**{_seconds(kill['time'])}**")
    lines.append(f"HP **{attacker['hp']:g}**  ·  Armor {armor.get(4, 0):g}/{armor.get(3, 0):g}")
    if attacker['range']:
        lines.append(f"Range {attacker['range']:g}")
    cost = cost_str(attacker['cost'])
    if cost:
        lines.append(f"Cost {cost}")
    return '\n'.join(lines)


def vs_embed(report, prefix='?'):
    a, b, duel = report['a'], report['b'], report['duel']
    winner = {'a': a, 'b': b}.get(duel['winner'])
    classification = (winner or a).get('classification', 'Other')
    color = unit_style(classification)[1]
    embed = discord.Embed(title=f"{_label(a)}  vs  {_label(b)}", color=color)

    lines = []
    if winner:
        left = duel.get('winner_hp_left')
        hp = f" with ~**{left}** HP left" if left is not None else ''
        lines.append(f"🏆 **{winner['name']}** wins 1v1{hp}")
    else:
        lines.append("🤝 Even fight: both die at about the same time")
    ratio = duel.get('value_ratio')
    if ratio is not None:
        if not math.isfinite(ratio):
            lines.append(f"💰 The {b['name']} can't hurt the {a['name']}")
        elif ratio == 0:
            lines.append(f"💰 The {a['name']} can't hurt the {b['name']}")
        elif ratio >= 1.1:
            lines.append(f"💰 For equal resources the **{a['name']}** is ~**{ratio:.1f}×** as cost-effective")
        elif ratio <= 1 / 1.1:
            lines.append(f"💰 For equal resources the **{b['name']}** is ~**{1 / ratio:.1f}×** as cost-effective")
        else:
            lines.append("💰 About even for equal resources")
    embed.description = '\n'.join(lines)

    embed.add_field(name=f"⚔️ {_label(a)}", value=_side_text(a, b, duel['a_kills_b']), inline=True)
    embed.add_field(name=f"⚔️ {_label(b)}", value=_side_text(b, a, duel['b_kills_a']), inline=True)

    notes = []
    for side in (a, b):
        if side.get('civ') and side.get('can_train') is False:
            notes.append(f"⚠️ {side['civ']} can't train the {side['name']}")
    if a.get('civ') or b.get('civ'):
        for side in (a, b):
            if side.get('civ'):
                applied = ', '.join(side['applied']) if side['applied'] else 'none that change these stats'
                notes.append(f"🔧 {side['civ']}: {applied}")
            else:
                notes.append(f"🔧 {side['name']}: no upgrades (no civ given)")
    else:
        notes.append(f"🔧 No upgrades. Add civs to apply their blacksmith upgrades: "
                     f"`{prefix}vs paladin franks vs halberdier britons`")
    ranged = [s for s in (a, b) if s['range']]
    if len(ranged) == 1:
        shooter = ranged[0]
        notes.append(f"🏹 The {shooter['name']} has range {shooter['range']:g}. With micro it gets free "
                     f"shots, so it does better than this")
    if any(s.get('classification') == 'Monk' for s in (a, b)):
        notes.append("📿 Monks convert instead of dealing damage; this only counts damage")
    embed.add_field(name='Notes', value='\n'.join(notes)[:1024], inline=False)
    embed.set_footer(text="Simple 1v1 math: no civ bonuses, unique techs, charge attacks, "
                          "pathing or micro")
    return embed


def _short(text, limit=110):
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def _army_names(*armies):
    return ' + '.join(plural(a['name']) for a in armies if a)


def _bullets(lines, limit=4):
    return '\n'.join(f"• {_short(line)}" for line in lines[:limit])


def _plan_fields(embed, plan):
    opening, castle, imperial = plan['opening'], plan['castle'], plan['imperial']

    lines = [f"**{opening['label']}**", _bullets(opening['why'], 3)]
    if opening.get('answer'):
        lines.append(f"👀 They'll likely open **{opening['enemy_label']}**: {opening['answer']}")
    for label, answer in opening['enemy_alternatives']:
        lines.append(f"↪ If they go {label} instead: {answer}")
    embed.add_field(name='1️⃣ Opening (Feudal Age)', value='\n'.join(l for l in lines if l)[:1024],
                    inline=False)

    if castle['core']:
        lines = [f"**{_army_names(castle['core'], castle['support'])}**", _bullets(castle['why'])]
        embed.add_field(name='2️⃣ Transition (Castle Age)', value='\n'.join(l for l in lines if l)[:1024],
                        inline=False)

    if imperial['core']:
        lines = [f"**{_army_names(imperial['core'], imperial['support'])}**"]
        extras = []
        if imperial['trash']:
            extras.append(f"Trash: {plural(imperial['trash']['name'])}")
        if imperial['siege']:
            extras.append(f"Siege: {imperial['siege']}")
        if extras:
            lines.append('  ·  '.join(extras))
        lines.append(_bullets(imperial['why']))
        for avoid in imperial['avoid']:
            lines.append(f"⚠️ Don't mass {plural(avoid['name'])}: their {plural(avoid['counter'])} "
                         f"counter them")
        embed.add_field(name='3️⃣ Late game (Imperial Age)', value='\n'.join(l for l in lines if l)[:1024],
                        inline=False)


def _expected_line(plan, enemy_name):
    steps = [plan['opening']['enemy_label']]
    if plan['castle']['enemy']:
        steps.append(plural(plan['castle']['enemy'][0]['name']))
    if plan['imperial']['enemy']:
        steps.append(_army_names(*plan['imperial']['enemy']))
    return f"🔮 **{enemy_name} usually go:** {' → '.join(steps)}"


def _map_field(embed, on_map):
    """?matchup ... <map>: the map type, tips, and how both civs do there."""
    profile = on_map['profile']
    lines = [map_type_line(profile)]
    for civ, fit, rate in on_map['rows']:
        parts = []
        if fit:
            _, rank, of = fit['roles'][0]
            parts.append(f"#{rank} of {of} civs for this map ({fit_verdict(rank, of).lower()})")
        if rate:
            parts.append(f"{rate['rate']:.1%} win rate ({_games(rate['games'])} games)")
        lines.append(f"**{civ}:** {'  ·  '.join(parts) or '-'}")
    fresh = on_map['stats'] if on_map['stats'] and not on_map['stats']['stale'] else None
    embed.add_field(name=f"🗺️ On {profile['name']}", value='\n'.join(lines)[:1024], inline=False)
    return _stats_source(fresh, on_map['stats'])


def matchup_embed(report, prefix='?', on_map=None):
    civ1, civ2 = report['civ1'], report['civ2']
    n1, n2 = civ1['name'], civ2['name']
    where = f" on {on_map['profile']['name']}" if on_map else ''
    embed = discord.Embed(title=f"{n1}  vs  {n2}{where}: game plan", color=civ_color(civ1.get('civ_type')))
    lines = [f"**You ({n1}):** {civ_type_line(civ1.get('civ_type')) or '-'}",
             f"**Enemy ({n2}):** {civ_type_line(civ2.get('civ_type')) or '-'}"]
    plan = report.get('plan')
    if plan:
        lines.append(_expected_line(plan, n2))
    if plan and plan.get('map'):
        lines += [f"💡 {tip}" for tip in plan['map']['tips']]
    embed.description = '\n'.join(lines)

    source = _map_field(embed, on_map) if on_map else None
    if plan:
        _plan_fields(embed, plan)

    # land only: the plan doesn't cover water
    edges = []
    for name, key in ((n1, 'civ1_edge'), (n2, 'civ2_edge')):
        best = [e['best'] for e in report[key] if e['building'] != 'Dock'][:5]
        if best:
            edges.append(f"**{name}:** {', '.join(best)}")
    for name, key in ((n1, 'civ1_lacks'), (n2, 'civ2_lacks')):
        lacks = [t for t in report[key] if t not in UNIT_TYPE_TECHS['Ship']]
        if lacks:
            edges.append(f"**{name} lack:** {', '.join(lacks[:6])}")
    if edges:
        embed.add_field(name='💪 Tech tree edges', value='\n'.join(edges)[:1024], inline=False)

    if source:
        embed.set_footer(text=f"Built from tech trees, civ bonuses, unit counters and the map type, not a pro "
                              f"build order  ·  {source}")
    else:
        embed.set_footer(text=f"Built from tech trees, civ bonuses and unit counters, not a pro build "
                              f"order  ·  {prefix}vs <unit> {n1.lower()} vs <unit> {n2.lower()} to test a fight  ·  "
                              f"{prefix}matchup {n1.lower()} {n2.lower()} <map> for a map")
    return embed


# ----------------------------------------------------------------------
# ?map
# ----------------------------------------------------------------------

MAP_COLOR = 0xC27C0E


def _games(count):
    return f"{count / 1000:.1f}k" if count >= 1000 else str(count)


def _date(value):
    return f"{value.day} {value.strftime('%b %Y')}"


def map_type_line(profile):
    return f"{STYLE_LABELS[profile['style']]}{WATER_LABELS[profile['water']]}"


def _pick_lines(picks, stats):
    lines = []
    for index, pick in enumerate(picks, 1):
        rate = ''
        if stats:
            games, win_rate = stats['civs'].get(map_key(pick['civ']), (0, None))
            if win_rate is not None and games >= 100:
                rate = f"  ·  {win_rate:.1%} ({_games(games)} games)"
        lines.append(f"**{index}. {pick['civ']}**{rate}\n{' · '.join(pick['reasons'])}")
    return '\n'.join(lines)[:1024]


def map_embed(profile, picks, ladder, stats, prefix='?', civ_names=()):
    embed = discord.Embed(title=f"🗺️ {profile['name']}: best civs ({ladder})", color=MAP_COLOR)
    lines = [map_type_line(profile)]
    if profile['note']:
        lines.append(_short(profile['note'], 200))
    if profile['guessed']:
        lines.append("*Map type guessed from its in-game description*")
    embed.description = '\n'.join(lines)

    fresh = stats if stats and not stats['stale'] else None
    if 'picks' in picks:
        embed.add_field(name='🏆 Best picks', value=_pick_lines(picks['picks'], fresh), inline=False)
    else:
        embed.add_field(name='🛡️ Pocket', value=_pick_lines(picks['pocket'], fresh), inline=False)
        embed.add_field(name='🏹 Flank', value=_pick_lines(picks['flank'], fresh), inline=False)

    if fresh:
        names = {map_key(c): c for c in civ_names}
        best = MapSources.best_win_rates(fresh)
        if best:
            value = '\n'.join(f"{names.get(civ, civ.title())}: **{rate:.1%}** ({_games(games)} games)"
                              for civ, games, rate in best)
            embed.add_field(name='📊 Highest win rates on this map', value=value, inline=False)
    source = _stats_source(fresh, stats)
    other = '1v1' if ladder == 'team' else 'team'
    embed.set_footer(text=f"Picks from tech trees, civ bonuses and map type  ·  {source}  ·  "
                          f"{prefix}map {profile['name'].lower()} {other}  ·  "
                          f"{prefix}map {profile['name'].lower()} <civ> for one civ")
    return embed


def _stats_source(fresh, stats):
    if fresh:
        return f"Win rates: aoe2-guide community stats from {_date(fresh['generated'])}"
    if stats:
        return f"Win rates hidden: the newest community stats are from {_date(stats['generated'])}"
    return "No win-rate data for this map"


ROLE_LABELS = {'pocket': '🛡️ Pocket', 'flank': '🏹 Flank'}


def _rank_mark(rank, of):
    share = rank / of
    return '✅' if share <= 0.33 else '⚠️' if share > 0.67 else '➖'


def map_civ_embed(profile, fit, ladder, stats, prefix='?', plan=None):
    """?map arabia franks: how one civ fits a map."""
    civ = fit['civ']
    embed = discord.Embed(title=f"🗺️ {civ} on {profile['name']} ({ladder})", color=MAP_COLOR)
    best = min(rank / of for _, rank, of in fit['roles'])
    rank, of = next((r, o) for _, r, o in fit['roles'] if r / o == best)
    lines = [map_type_line(profile)]
    if profile['guessed']:
        lines.append("*Map type guessed from its in-game description*")
    if len(fit['roles']) == 1:
        lines.append(f"**{fit_verdict(rank, of)}**: #{rank} of {of} civs for this map")
    else:
        lines.append(f"**{fit_verdict(rank, of)}** as a team civ")
        lines += [f"{ROLE_LABELS[role]}: #{r} of {o}  ·  {fit_verdict(r, o).split()[0].lower()}"
                  for role, r, o in fit['roles']]
    embed.description = '\n'.join(lines)

    lines = [f"{_rank_mark(c['rank'], c['of'])} **{c['label']}**: #{c['rank']}"
             + (f"  ·  {c['note']}" if c['note'] else '') for c in fit['components']]
    if lines:
        embed.add_field(name=f"What this map rewards (rank of {of} civs)", value='\n'.join(lines)[:1024],
                        inline=False)

    if plan:
        steps = [plan['opening']] + [s for s in (plan['castle'], ' + '.join(plan['imperial'])) if s]
        lines = [f"**{' → '.join(steps)}**"]
        if plan['navy']:
            lines.append(f"🌊 Navy: {plan['navy']}")
        lines += [f"💡 {tip}" for tip in plan['tips']]
        embed.add_field(name='📋 Game plan on this map', value='\n'.join(lines)[:1024], inline=False)

    fresh = stats if stats and not stats['stale'] else None
    if fresh:
        rate = MapSources.civ_win_rate(fresh, civ)
        if not rate:
            value = f"No {civ} games on this map in the stats"
        else:
            value = f"**{rate['rate']:.1%}** ({_games(rate['games'])} games)"
            if rate['rank']:
                value += f"  ·  #{rate['rank']} of {rate['of']} civs by win rate"
            else:
                value += "  ·  too few games to rank"
        embed.add_field(name='📊 Win rate on this map', value=value, inline=False)
    embed.set_footer(text=f"Ranked on tech trees, civ bonuses and map type  ·  {_stats_source(fresh, stats)}  ·  "
                          f"{prefix}map {profile['name'].lower()} for the best civs  ·  "
                          f"{prefix}matchup {civ.lower()} <enemy> {profile['name'].lower()} for a plan vs a civ")
    return embed


def map_pool_embed(pools, profile_for, prefix='?'):
    embed = discord.Embed(title="🗺️ Ranked map pool", color=MAP_COLOR)
    found = False
    for ladder, label in (('1v1', '⚔️ 1v1'), ('team', '👥 Team')):
        pool = pools.get(ladder)
        if not pool:
            continue
        found = True
        lines = [f"**{name}**  ·  {map_type_line(profile_for(name))}" for name, _ in pool[:15]]
        embed.add_field(name=label, value='\n'.join(lines)[:1024], inline=True)
    if found:
        embed.description = "Maps played on the ranked ladder in the last two weeks."
    else:
        embed.description = ("Couldn't load the current map pool from aoe2companion. "
                             f"You can still ask for any map: `{prefix}map arabia`.")
    embed.set_footer(text=f"{prefix}map <map> for civ picks  ·  {prefix}map <map> team for team games  ·  "
                          f"{prefix}map <map> <civ> for one civ")
    return embed


# ----------------------------------------------------------------------
# ?analyze
# ----------------------------------------------------------------------

REPLAY_COLOR = 0x1ABC9C
# DE player colours by colour id (0 = blue)
COLOR_EMOJI = ['🔵', '🔴', '🟢', '🟡', '🩵', '🟣', '⚪', '🟠']


def _player_title(player):
    color = player.get('color_id')
    dot = COLOR_EMOJI[color] + ' ' if isinstance(color, int) and 0 <= color < len(COLOR_EMOJI) else ''
    parts = [f"{dot}{player['name']}"]
    if player.get('civ'):
        parts.append(player['civ'])
    if player.get('rating'):
        parts.append(str(player['rating']))
    trophy = ' 🏆' if player.get('winner') else ''
    return '  ·  '.join(parts) + trophy


def _units(counter, count=4):
    return ', '.join(f"{name} ×{amount}" for name, amount in counter.most_common(count))


def _ages_line(ages, estimated=()):
    reached = [f"{age} {'by ' if age in estimated else ''}{clock(ages[age][1])}"
               for age in ('Feudal', 'Castle', 'Imperial') if age in ages]
    return ' · '.join(reached) or 'stayed in Dark Age'


def _player_value(player, detailed):
    lines = [f"**Ages:** {_ages_line(player['ages'], player.get('ages_estimated', ()))}"]
    if player.get('opening_label'):
        lines.append(f"**Opening:** {player['opening_label']}")
    if player['castle_army']:
        lines.append(f"**Castle Age army:** {_units(player['castle_army'], 3)}")
    if player['imperial_army']:
        lines.append(f"**Imperial army:** {_units(player['imperial_army'], 3)}")
    if not player['castle_army'] and not player['imperial_army'] and player['army']:
        lines.append(f"**Army:** {_units(player['army'], 3)}")
    if detailed and player['build_order']:
        steps = ' · '.join(f"{clock(t)} {name}" for t, name in player['build_order'])
        lines.append(f"**Build order:** {_short(steps, 420)}")
    if detailed and player['eco']:
        eco = sorted(player['eco'], key=lambda item: item[1])
        lines.append("**Eco upgrades:** " + _short(' · '.join(f"{name} {clock(t)}" for name, t in eco), 260))
    apm = 'AI player' if player.get('ai') else f"**APM:** {player['apm']}"
    lines.append(f"**Villagers:** {player['villagers']}  ·  {apm}")
    return '\n'.join(lines)[:1024]


def _plan_lines(checks, prefix):
    lines = []
    for check in checks:
        mark = '✅' if check['opening_matches'] else '❌'
        line = (f"{mark} **{check['name']}** ({check['civ']} vs {check['enemy_civ']}) opened "
                f"{check['opening_label'] or 'with nothing clear'}; the plan says {check['planned_label']}")
        if check['castle_planned']:
            mark = '✅' if check['castle_matches'] else '❌'
            played = ', '.join(check['castle_played']) or 'little army'
            line += f"\n{mark} Castle Age: {played}; the plan says {check['castle_planned']}"
        lines.append(line)
    lines.append(f"`{prefix}matchup {checks[0]['civ'].lower()} {checks[0]['enemy_civ'].lower()}` for the full plan")
    return '\n'.join(lines)[:1024]


def analysis_embed(report, prefix='?'):
    players = report['players']
    if len(players) == 2:
        title = f"📼 {players[0]['name']} vs {players[1]['name']}"
    else:
        title = f"📼 {len(players)}-player game"
    embed = discord.Embed(title=title[:256], color=REPLAY_COLOR)

    lines = []
    where = f"🗺️ **{report['map']}**  ·  " if report['map'] else ''
    lines.append(f"{where}⏱️ {clock(report['duration'])}")
    winners = [p['name'] for p in players if p.get('winner')]
    if winners:
        lines.append(f"🏆 **{', '.join(winners)}** won")
    resigned = [f"{p['name']} at {clock(p['resigned'])}" for p in players if p.get('resigned') is not None]
    if resigned:
        lines.append(f"🏳️ Resigned: {', '.join(resigned)}")
    embed.description = '\n'.join(lines)

    detailed = len(players) <= 2
    for player in players[:8]:
        embed.add_field(name=_player_title(player)[:256], value=_player_value(player, detailed), inline=False)
    if report['plan_check']:
        embed.add_field(name='🧭 Compared to the ?matchup plan', value=_plan_lines(report['plan_check'], prefix),
                        inline=False)

    version = f"game version {report['save_version']}" if report['save_version'] else 'unknown game version'
    if report['source'] == 'backup':
        source = f"⚠️ Backup mode: the replay parser doesn't support this {version} yet (see {prefix}replaydebug)"
        source += (", so names and civs come from aoe2companion" if report.get('match_info')
                   else ", so names, civs and the map are unknown")
    elif report['source'] == 'mgz':
        source = f"Read with mgz ({version})"
    else:
        source = f"Read with the patched parser ({version})"
    estimated = any(p.get('ages_estimated') for p in players)
    ages_note = ("Age-ups = click + research time; \"by\" = from the first thing built that needs the age"
                 if estimated else "Age-ups = click + research time")
    embed.set_footer(text=f"{source}  ·  {ages_note}  ·  Queued units include cancelled ones")
    return embed


def replay_debug_embed(report, prefix='?'):
    """?replaydebug: how far the header parser gets, and the bytes where it stops."""
    failure = report['failure']
    ok = failure is None
    embed = discord.Embed(title="🔧 Replay parser check", color=REPLAY_COLOR if ok else discord.Color.red())
    lines = [f"Game **{report['game_version']}**, save version **{report['save_version']}**  ·  "
             f"patched up to {report['patched_up_to']}"]
    if report['newer']:
        lines.append("⚠️ This replay is from a newer game version than the patches.")
    parser = report['parser']
    lines.append({'patched': f"✅ `{prefix}analyze` reads it with the patched parser.",
                  'mgz': f"✅ `{prefix}analyze` reads it with mgz (the patched parser fails: patch it or update "
                         "`PATCHED_UP_TO`)."}.get(parser, f"❌ No parser reads the header: `{prefix}analyze` runs in "
                                                          "backup mode."))
    embed.description = '\n'.join(lines)

    stages = [f"✅ `{stage}` bytes {start:,}–{end:,}" for stage, start, end in report['stages']]
    if failure:
        stages.append(f"❌ `{failure['stage']}` started at {failure['start']:,}, stopped at "
                      f"**{failure['pos']:,}**")
    embed.add_field(name="Header sections", value='\n'.join(stages)[:1024], inline=False)

    if failure:
        strings = '\n'.join(f"{pos:>9,}: {text!r}" for pos, text in failure['strings']) or 'none'
        embed.add_field(name="Error", value=f"`{failure['error'][:200] or 'no message'}`", inline=False)
        embed.add_field(name="Last DE strings before it", value=f"```\n{strings}\n```"[:1024], inline=False)
        nxt = failure['next_marker']
        marker = f"\nNext DE string marker (60 0a) at {nxt[0]:,}: **+{nxt[1]} bytes**" if nxt else ''
        embed.add_field(name=f"Bytes around {failure['pos']:,}",
                        value=(f"before:```\n{failure['before']}\n```at:```\n{failure['at']}\n```"
                               f"{marker}")[:1024], inline=False)
        save = report['save_version']
        if report['newer']:
            fix = (f"In `{failure['stage']}` of `manager/replays/header.py`, add the new field behind "
                   f"`if save >= {save}:` (often an extra `de_string(data)` or `data.read(n)`), like the "
                   f"`PATCH 68.0` lines. Then set `PATCHED_UP_TO = {save}` and check again.")
        else:
            fix = (f"This replay is older than the patches ({report['patched_up_to']}), so it isn't a new "
                   f"field: a version check in `{failure['stage']}` of `manager/replays/header.py` has the "
                   f"wrong bounds for save {save} (a field read too early or skipped). Look for the "
                   f"`save >=` / `> save` checks around this point. Leave `PATCHED_UP_TO` as it is.")
        embed.add_field(name="How to fix", value=fix, inline=False)

    body = report['body']
    embed.add_field(name="Game actions (backup mode)", inline=False, value=(
        f"❌ {body['error']}" if 'error' in body else
        f"✅ {body['actions']:,} player actions, {body['minutes']:.0f} min of game time"))
    embed.set_footer(text=report['filename'] or 'replay')
    return embed


# ----------------------------------------------------------------------
# Quiz
# ----------------------------------------------------------------------

def _wait_text(seconds):
    if seconds < 3600:
        return f"{seconds // 60} minutes"
    if seconds < 86400:
        return f"{seconds // 3600} hour" + ('s' if seconds >= 7200 else '')
    days = seconds // 86400
    return f"{days} day" + ('s' if days > 1 else '')


def quiz_question_embed(question, category):
    title, _ = CATEGORIES[category]
    options = '\n'.join(f"**{LETTERS[i]}.** {option}" for i, option in enumerate(question.options))
    embed = discord.Embed(title=f"🎓 Quiz  ·  {title}", color=QUIZ_COLOR,
                          description=f"{question.prompt}\n\n{options}")
    embed.set_footer(text="Pick an answer below  ·  wrong answers come back sooner")
    return embed


def quiz_result_embed(result):
    question = result['question']
    picked = LETTERS[result['choice']]
    answer = f"**{LETTERS[question.answer]}. {question.options[question.answer]}**"
    if result['correct']:
        embed = discord.Embed(title="✅ Correct!", color=GREEN)
        embed.description = f"{question.prompt}\n\n{answer}\n\n{question.explanation}"
        embed.set_footer(text=f"Asked again in {_wait_text(INTERVALS[result['box']])}")
    else:
        embed = discord.Embed(title=f"❌ Not quite (you picked {picked})", color=RED)
        embed.description = f"{question.prompt}\n\nThe answer is {answer}\n\n{question.explanation}"
        embed.set_footer(text="This one comes back in a minute or two")
    return embed


def quiz_stats_embed(stats, name, prefix='?'):
    embed = discord.Embed(title=f"🎓 Quiz progress  ·  {name}", color=QUIZ_COLOR)
    if not stats['answered']:
        embed.description = f"No answers yet. Start with `{prefix}quiz`."
        return embed
    embed.description = (f"**{stats['right']}/{stats['answered']}** answers right "
                         f"({stats['right'] / stats['answered']:.0%}) over {stats['questions']} questions")
    for category, values in stats['per_category'].items():
        title, _ = CATEGORIES[category]
        embed.add_field(name=title, inline=True,
                        value=f"Seen **{values['seen']}**/{values['total']}\nMastered **{values['mastered']}**")
    if stats['weakest']:
        embed.add_field(name='📌 Practice these', inline=False,
                        value='\n'.join(f"{label}  ({right}✅ {wrong}❌)"
                                        for label, right, wrong in stats['weakest']))
    embed.set_footer(text="Mastered = answered right 4 times in a row, spread over days")
    return embed


# ----------------------------------------------------------------------
# Last game
# ----------------------------------------------------------------------

def _duration(seconds):
    if not seconds:
        return ''
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes}:{secs:02d}"


def lastgame_embed(summary, profile, profile_url, prefix='?'):
    me = summary['me']
    name = profile.get('name') or (me or {}).get('name') or '?'
    if me and me.get('won') is True:
        result, color = 'Victory', GREEN
    elif me and me.get('won') is False:
        result, color = 'Defeat', RED
    elif not summary['finished']:
        result, color = 'In progress', QUIZ_COLOR
    else:
        result, color = 'Finished', 0x95A5A6
    embed = discord.Embed(title=f"{name}  ·  {result}  ·  {summary['map']}",
                          url=summary['url'] or None, color=color)

    details = [summary['mode']]
    if summary['duration_ingame']:
        details.append(f"{_duration(summary['duration_ingame'])} in-game")
    if summary['started']:
        details.append(discord.utils.format_dt(summary['started'], 'R'))
    embed.description = '  ·  '.join(d for d in details if d)

    for index, team in enumerate(summary['teams'], 1):
        won = any(p.get('won') for p in team)
        lines = []
        for player in team:
            rating = ''
            if player['rating']:
                diff = player['diff']
                rating = f"  ·  {player['rating']}" + (f" ({diff:+d})" if isinstance(diff, int) else '')
            who = f"**{player['name']}**" if player['me'] else player['name']
            lines.append(f"{who}  ·  {player['civ']}{rating}")
        embed.add_field(name=f"Team {index}" + ('  🏆' if won else ''), value='\n'.join(lines)[:1024],
                        inline=True)

    footer = 'Data: aoe2companion.com'
    if me and len(summary['teams']) == 2 and all(len(t) == 1 for t in summary['teams']):
        opponent = next(p for t in summary['teams'] for p in t if not p['me'])
        footer = (f"{prefix}matchup {me['civ'].lower()} {opponent['civ'].lower()} to review the "
                  f"matchup  ·  " + footer)
    embed.set_footer(text=footer)
    embed.set_author(name='Player profile', url=profile_url)
    return embed
