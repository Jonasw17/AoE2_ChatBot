"""
Embed builders for civilization info (?civ, ?compare).

Discord can't color text inside embeds (ANSI code blocks don't render on mobile), so
readability comes from the embed color, icons, bold numbers and a clear structure.
"""
import re

import discord
from rapidfuzz import fuzz, process

# Civ type keyword -> (icon, embed color). The first type in "X and Y civilization"
# decides the color.
CIV_TYPE_STYLE = {
    'cavalry archer': ('🏹', 0xD4AC0D),
    'foot archer':    ('🎯', 0x27AE60),
    'archer':         ('🎯', 0x27AE60),
    'infantry':       ('⚔️', 0xC0392B),
    'cavalry':        ('🐎', 0xE67E22),
    'naval':          ('⚓', 0x2E86C1),
    'siege':          ('💣', 0x7F8C8D),
    'defensive':      ('🛡️', 0x8D6E63),
    'monk':           ('📿', 0x8E44AD),
    'gunpowder':      ('💥', 0x34495E),
    'elephant':       ('🐘', 0x16A085),
    'camel':          ('🐪', 0xCA8A3B),
    'counter-units':  ('🔄', 0x95A5A6),
}
DEFAULT_STYLE = ('🏛️', 0xF1C40F)

AGE_LABELS = {3: ('🏰', 'Castle Age'), 4: ('👑', 'Imperial Age')}

TECH_TREE_URL = "https://aoe2techtree.net/#{civ}"
CREST_URL = "https://aoe2techtree.net/img/Civs/{civ}.png"

# +40%, -50, +1/+2, +20/30%, 25%, +5/10/15% (not digits inside words)
_NUMBER = re.compile(r'(?<![\w/+-])([+-]?\d+(?:\.\d+)?(?:/[+-]?\d+(?:\.\d+)?)*%?)(?![\w/])')


def _style_parts(civ_type):
    """'Infantry and Cavalry civilization' -> [('⚔️', 'Infantry', color), ('🐎', 'Cavalry', color)]"""
    text = re.sub(r'\s*civilization\s*$', '', civ_type or '', flags=re.IGNORECASE)
    parts = []
    for part in re.split(r'\s+and\s+', text):
        part = part.strip()
        if not part:
            continue
        icon, color = CIV_TYPE_STYLE.get(part.lower(), DEFAULT_STYLE)
        parts.append((icon, part, color))
    return parts


def civ_color(civ_type):
    parts = _style_parts(civ_type)
    return discord.Color(parts[0][2] if parts else DEFAULT_STYLE[1])


def civ_type_line(civ_type):
    parts = _style_parts(civ_type)
    if not parts:
        return ''
    return '  ·  '.join(f"{icon} **{name}**" for icon, name, _ in parts) + '  civilization'


def bold_numbers(text):
    return _NUMBER.sub(r'**\1**', text)


def split_name_detail(text):
    """'Nomads (Lost Houses do not ...)' -> ('Nomads', 'Lost Houses do not ...')"""
    m = re.match(r'^\s*(.+?)\s*\((.*)\)\s*$', text)
    return (m.group(1), m.group(2)) if m else (text.strip(), '')


def split_unique_units(entries):
    """['Chu Ko Nu (Foot Archer), Dragon Ship (Warship)'] -> [('Chu Ko Nu', 'Foot Archer'), ...]"""
    units = []
    for entry in entries:
        found = re.findall(r'([^,(]+?)\s*\(([^)]*)\)', entry)
        units += [(name.strip(), kind.strip()) for name, kind in found] or [(entry.strip(), '')]
    return units


def _clean_tree_name(name):
    return ' '.join(re.sub(r'<br\s*/?>', ' ', name or '').split()).lower()


def unique_tech_ages(tree):
    """{unique tech name (lower): age_id} from a civ's tech tree."""
    ages = {}
    for item in (tree or {}).get('units_techs', []):
        if item.get('node_type') == 'UniqueTech' and item.get('age_id'):
            ages[_clean_tree_name(item.get('name'))] = item['age_id']
    return ages


def _tech_age(ages, tech_name):
    """Age of a unique tech; tolerates spelling differences between the civ text and the
    tree ('Ming Guang Armor' vs 'Ming-Kuang Armor')."""
    key = tech_name.lower()
    if key in ages:
        return ages[key]
    match = process.extractOne(key, list(ages), scorer=fuzz.ratio, score_cutoff=80)
    return ages[match[0]] if match else None


def _truncate(text, limit=1024):
    return text if len(text) <= limit else text[:limit - 3] + '...'


def civ_embed(civ, prefix='?', compact=False):
    """Embed for one civilization. compact=True is used for ?compare."""
    name = civ['name']
    civ_type = civ.get('civ_type', '')
    embed = discord.Embed(
        title=name,
        url=TECH_TREE_URL.format(civ=name.replace(' ', '')),
        description=civ_type_line(civ_type) or None,
        color=civ_color(civ_type),
    )
    embed.set_thumbnail(url=CREST_URL.format(civ=name.lower().replace(' ', '')))

    bonuses = civ.get('bonuses', [])
    if bonuses:
        embed.add_field(name='📈 Bonuses',
                        value=_truncate('\n'.join(f"• {bold_numbers(b)}" for b in bonuses)),
                        inline=False)

    team_bonus = civ.get('team_bonus', '')
    if team_bonus:
        embed.add_field(name='🤝 Team Bonus', value=_truncate(bold_numbers(team_bonus)),
                        inline=False)

    units = split_unique_units(civ.get('unique_units', []))
    if units:
        lines = [f"**{unit}**" + (f"  ·  {kind}" if kind else '') for unit, kind in units]
        embed.add_field(name='⭐ Unique Unit' + ('s' if len(units) > 1 else ''),
                        value=_truncate('\n'.join(lines)), inline=False)

    techs = civ.get('unique_techs', [])
    if techs:
        ages = unique_tech_ages(civ.get('tech_tree'))
        lines = []
        for index, tech in enumerate(techs):
            tech_name, detail = split_name_detail(tech)
            age = _tech_age(ages, tech_name) or (3 + index if index < 2 else None)
            icon, age_name = AGE_LABELS.get(age, ('📜', ''))
            head = f"{icon} **{tech_name}**" + (f"  ·  *{age_name}*" if age_name and not compact else '')
            lines.append(f"{head}\n{bold_numbers(detail)}" if detail else head)
        embed.add_field(name='📜 Unique Techs', value=_truncate('\n'.join(lines)), inline=False)

    upgraded = civ.get('fully_upgraded') or {}
    if upgraded.get('full'):
        if compact:
            value = ', '.join(unit for _, units in upgraded['full'] for unit in units)
        else:
            value = '\n'.join(f"**{building}:** {', '.join(units)}" for building, units in upgraded['full'])
            almost = upgraded.get('almost') or []
            if almost:
                shown = ', '.join(f"{unit} *(no {missing})*" for unit, missing in almost[:6])
                value += f"\n*One upgrade short:* {shown}"
        embed.add_field(name='💪 Fully upgraded', value=_truncate(value), inline=False)

    if compact:
        embed.set_footer(text=f"{prefix}civ {name.lower()} for details")
    else:
        embed.set_footer(text=f"Title links to the full tech tree  ·  {prefix}compare {name.lower()} <civ>")
    return embed


# ----------------------------------------------------------------------
# Units (?unit, ?counter)
# ----------------------------------------------------------------------

UNIT_TYPE_STYLE_KEY = {'Ship': 'naval'}


def unit_style(classification):
    key = UNIT_TYPE_STYLE_KEY.get(classification, (classification or '').lower())
    icon, color = CIV_TYPE_STYLE.get(key, ('🔹', 0x95A5A6))
    return icon, discord.Color(color)


def cost_str(cost):
    """{'Food': 60, 'Gold': 75} -> '60F 75G'"""
    if not isinstance(cost, dict):
        return str(cost) if cost else ''
    parts = [f"{cost[key]}{key[0]}" for key in ('Food', 'Wood', 'Gold', 'Stone') if cost.get(key)]
    return ' '.join(parts) or 'free'


def _attack_line(unit):
    parts = [str(unit.get('Attack', 0))]
    parts += [f"+{value} {name}" for name, value in unit.get('Attacks_Parsed', {}).items()
              if name != 'Base' and value > 0]
    return ', '.join(parts)


def _armor_line(unit):
    armor = unit.get('Armor_Parsed', {})
    line = f"{armor.get('Melee', 0)}/{armor.get('Pierce', 0)}"
    extra = [f"+{v} {k}" for k, v in armor.items() if k not in ('Melee', 'Pierce') and v > 0]
    return line + (f" ({', '.join(extra)})" if extra else '')


def _stats_block(unit):
    lines = []
    if unit.get('HP') is not None:
        lines.append(f"**HP** {unit['HP']}")
    lines.append(f"**Attack** {_attack_line(unit)}")
    lines.append(f"**Armor** {_armor_line(unit)}")
    rng = unit.get('Range') or 0
    if rng > 0:
        min_range = unit.get('MinRange') or 0
        lines.append(f"**Range** {f'{min_range}-' if min_range else ''}{rng}")
        accuracy = unit.get('AccuracyPercent')
        if accuracy:
            lines.append(f"**Accuracy** {accuracy}%")
    rate = unit.get('ReloadTime')
    if rate:
        lines.append(f"**Attack Rate** {rate}s")
    if unit.get('Speed') is not None:
        lines.append(f"**Speed** {unit['Speed']}")
    if unit.get('LineOfSight') is not None:
        lines.append(f"**Line of Sight** {unit['LineOfSight']}")
    if unit.get('TrainTime') is not None:
        lines.append(f"**Train Time** {unit['TrainTime']}s")
    return '\n'.join(lines)


def _join_names(names, limit=900):
    text = ', '.join(names)
    return text if len(text) <= limit else text[:limit].rsplit(', ', 1)[0] + ', …'


def _availability_text(availability):
    available, missing = availability['available'], availability['missing']
    total = availability['total']
    if not missing:
        return f"All {total} civilizations"
    if not available:
        return "No civilization (scenario/campaign only)"
    if len(missing) <= len(available):
        return f"**{len(available)}/{total}** civs. All except:\n{_join_names(missing)}"
    return f"**{len(available)}/{total}** civs:\n{_join_names(available)}"


def _upgrade_line_text(steps, civ):
    parts = []
    for index, step in enumerate(steps):
        if civ and step.get('in_tree') is False and not step['current']:
            continue   # another civ's exclusive upgrade
        name = f"**{step['name']}**" if step['current'] else step['name']
        if civ and step['available'] is False:
            name = f"~~{step['name']}~~"
        detail = ''
        if index and step.get('cost'):
            time = f", {step['time']}s" if step.get('time') else ''
            detail = f" *({cost_str(step['cost'])}{time})*"
        parts.append(name + detail)
    return ' → '.join(parts)


def unit_embed(unit, prefix='?'):
    name = unit['name']
    civ = unit.get('Civ')
    classification = unit.get('Counter_Info', {}).get('classification', 'Other')
    icon, color = unit_style(classification)
    availability = unit.get('Availability')

    title = f"{name}  ·  {civ['name']}" if civ else name
    if civ and civ.get('civ_type'):
        color = civ_color(civ['civ_type'])
    embed = discord.Embed(title=title, color=color)

    lines = []
    flavour = unit.get('Description_Info', {}).get('description', '')
    if flavour:
        lines.append(f"*{flavour}*")
    where = unit.get('Production') or {}
    place = '  ·  '.join(p for p in (where.get('building'), where.get('age')) if p)
    if availability and availability['unique']:
        owners = ', '.join(availability['available'])
        kind = f"⭐ Unique unit of the **{owners}**"
    elif availability and availability['regional']:
        kind = f"{icon} Regional {classification.lower()} unit"
    else:
        kind = f"{icon} {classification} unit" if classification != 'Other' else ''
    lines.append('  ·  '.join(p for p in (kind, place) if p))
    embed.description = '\n'.join(l for l in lines if l)

    embed.add_field(name='📊 Stats', value=_stats_block(unit), inline=True)
    cost = unit.get('Cost')
    if cost:
        embed.add_field(name='💰 Cost', value=cost_str(cost), inline=True)

    desc = unit.get('Description_Info', {})
    if desc.get('strong_vs'):
        embed.add_field(name='✅ Strong vs', value=_truncate(', '.join(desc['strong_vs'])),
                        inline=False)
    if desc.get('weak_vs'):
        embed.add_field(name='❌ Weak vs', value=_truncate(', '.join(desc['weak_vs'])),
                        inline=False)

    steps = unit.get('Upgrade_Line') or []
    if len(steps) > 1:
        embed.add_field(name='⬆️ Upgrade Line', value=_truncate(_upgrade_line_text(steps, civ)),
                        inline=False)

    if civ:
        if civ['available']:
            status = f"✅ {civ['name']} can train the {name}"
        else:
            status = f"❌ {civ['name']} can't train the {name}"
        techs = civ.get('techs', {})
        missing = [tech for tech, ok in techs.items() if not ok]
        if techs:
            if missing:
                status += f"\nMissing: {', '.join(f'**{t}**' for t in missing)}"
            else:
                status += f"\nHas all {len(techs)} relevant upgrades"
        embed.add_field(name=f"🏳️ {civ['name']}", value=_truncate(status), inline=False)
    elif availability and not availability['unique']:
        embed.add_field(name='🌍 Available to', value=_availability_text(availability),
                        inline=False)

    lower = name.lower()
    if civ:
        embed.set_footer(text=f"{prefix}counter {lower} for counters  ·  "
                              "civ bonuses that change stats aren't included")
    else:
        embed.set_footer(text=f"{prefix}counter {lower}  ·  {prefix}unit {lower} <civ> "
                              "for one civ's version")
    return embed


def _bonus_range(entry):
    return f"+{entry['max']}" if entry['min'] == entry['max'] else f"+{entry['min']}–{entry['max']}"


def _civ_counter_line(entry):
    status = entry['status']
    line = f"**{entry['best']}** +{entry['bonus']}"
    if status and status['full']:
        line += '  ·  fully upgraded'
    elif status:
        missing = status['missing_units'] + status['missing_techs']
        if missing:
            line += f"  ·  no {', '.join(missing[:2])}"
    return line


def civ_counter_embed(unit, prefix='?'):
    """?counter <unit> <civ>: only the counters that civ can build."""
    name, civ = unit['name'], unit['Civ']
    counters = unit.get('Civ_Counters') or {'available': [], 'missing': []}
    embed = discord.Embed(title=f"Counters for {name}  ·  {civ['name']}",
                          color=civ_color(civ.get('civ_type')))
    desc = unit.get('Description_Info', {})
    if desc.get('weak_vs'):
        embed.description = f"🛡️ Countered by: {', '.join(desc['weak_vs'])}"

    generic = [e for e in counters['available'] if not e['unique']][:6]
    unique = [e for e in counters['available'] if e['unique']][:3]
    if generic:
        embed.add_field(name=f"✅ {civ['name']} can build", inline=False,
                        value='\n'.join(_civ_counter_line(e) for e in generic))
    else:
        embed.add_field(name=f"✅ {civ['name']} can build", inline=False,
                        value="No generic unit with bonus damage against it. Look at the "
                              "\"Countered by\" list above.")
    if unique:
        embed.add_field(name='⭐ Own unique units', inline=False,
                        value='\n'.join(f"**{e['best']}** +{e['bonus']}" for e in unique))
    if counters['missing']:
        embed.add_field(name=f"❌ Not in the {civ['name']} tech tree", inline=False,
                        value=', '.join(e['line'] for e in counters['missing'][:6]))
    embed.set_footer(text=f"{prefix}vs {name.lower()} <unit> {civ['name'].lower()} to test a matchup  ·  "
                          "bonus damage is per hit")
    return embed


def counter_embed(unit, prefix='?'):
    if unit.get('Civ'):
        return civ_counter_embed(unit, prefix)
    name = unit['name']
    classification = unit.get('Counter_Info', {}).get('classification', 'Other')
    icon, color = unit_style(classification)
    embed = discord.Embed(title=f"Counters for {name}", color=color)
    availability = unit.get('Availability')
    if availability and availability['unique']:
        embed.description = f"⭐ Unique unit of the **{', '.join(availability['available'])}**"
    elif classification != 'Other':
        embed.description = f"{icon} {classification} unit"

    desc = unit.get('Description_Info', {})
    embed.add_field(
        name='🛡️ Countered by',
        value=_truncate(', '.join(desc['weak_vs'])) if desc.get('weak_vs')
        else "The game description doesn't name counters.",
        inline=False,
    )

    sources = unit.get('Bonus_Damage_From') or []
    generic = [e for e in sources if not e['unique']][:6]
    unique = [e for e in sources if e['unique']][:6]
    if generic:
        embed.add_field(name='📉 Takes bonus damage from',
                        value='\n'.join(f"**{e['name']}** {_bonus_range(e)}" for e in generic),
                        inline=True)
    if unique:
        embed.add_field(name='⭐ Unique units',
                        value='\n'.join(f"**{e['name']}** {_bonus_range(e)}" for e in unique),
                        inline=True)

    if desc.get('strong_vs'):
        embed.add_field(name='⚔️ Effective against',
                        value=_truncate(', '.join(desc['strong_vs'])), inline=False)
    bonuses = [f"{label.removeprefix('vs ')} **+{value}**"
               for label, value in unit.get('Attacks_Parsed', {}).items()
               if label != 'Base' and value > 0]
    if bonuses:
        embed.add_field(name='📈 Deals bonus damage to', value=_truncate(', '.join(bonuses)),
                        inline=False)

    embed.set_footer(text=f"Add a civ for its options: {prefix}counter {name.lower()} britons  ·  "
                          "bonus damage is per hit")
    return embed
