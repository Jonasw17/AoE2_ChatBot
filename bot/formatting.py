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

    if compact:
        embed.set_footer(text=f"{prefix}civ {name.lower()} for details")
    else:
        embed.set_footer(text=f"Title links to the full tech tree  ·  {prefix}compare {name.lower()} <civ>")
    return embed
