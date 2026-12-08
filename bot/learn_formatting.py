"""Embeds for the learning commands: ?vs, ?matchup, ?quiz, ?lastgame."""
import math

import discord

from bot.formatting import civ_color, civ_type_line, cost_str, unit_style
from manager.quiz import CATEGORIES, INTERVALS, LETTERS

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


def _edge_lines(edges, other_name):
    lines = []
    for edge in edges[:8]:
        mine = f" *(no {edge['missing'][0]})*" if not edge['full'] and edge['missing'] else ''
        lines.append(f"**{edge['best']}**{mine}  ·  {other_name}: {edge['other']}")
    return '\n'.join(lines) or 'Nothing the other civ lacks'


def matchup_embed(report, prefix='?'):
    civ1, civ2 = report['civ1'], report['civ2']
    n1, n2 = civ1['name'], civ2['name']
    embed = discord.Embed(title=f"{n1}  vs  {n2}", color=civ_color(civ1.get('civ_type')))
    type_lines = [f"**{n1}:** {civ_type_line(civ1.get('civ_type')) or '-'}",
                  f"**{n2}:** {civ_type_line(civ2.get('civ_type')) or '-'}"]
    embed.description = '\n'.join(type_lines)

    embed.add_field(name=f"💪 Where {n1} is stronger", value=_edge_lines(report['civ1_edge'], n2)[:1024],
                    inline=False)
    embed.add_field(name=f"💪 Where {n2} is stronger", value=_edge_lines(report['civ2_edge'], n1)[:1024],
                    inline=False)

    lacks = []
    if report['civ1_lacks']:
        lacks.append(f"**{n1}:** {', '.join(report['civ1_lacks'])}")
    if report['civ2_lacks']:
        lacks.append(f"**{n2}:** {', '.join(report['civ2_lacks'])}")
    if lacks:
        embed.add_field(name='❌ Missing upgrades the other civ has', value='\n'.join(lacks)[:1024],
                        inline=False)

    uniques = []
    for civ_name, units in ((n1, report['civ1_unique']), (n2, report['civ2_unique'])):
        for unit in units:
            weak = f": weak vs {', '.join(unit['weak_vs'])}" if unit['weak_vs'] else ''
            uniques.append(f"**{unit['name']}** ({civ_name}){weak}")
    if uniques:
        embed.add_field(name='⭐ Unique units to watch', value='\n'.join(uniques)[:1024], inline=False)

    embed.set_footer(text=f"{prefix}counter <unit> {n2.lower()} for counters  ·  "
                          f"{prefix}vs <unit> {n1.lower()} vs <unit> {n2.lower()} to test a fight")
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
