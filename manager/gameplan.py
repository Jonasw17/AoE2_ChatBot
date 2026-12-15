"""
Game plans for ?matchup: an opening, a Castle Age transition and an Imperial Age army for
one civ against another.

How strong a civ is with an army type is computed from the data: which units and upgrades
its tech tree has by each age, its civ type ("Cavalry civilization"), and civ bonuses and
unique techs that mention the army type. Those follow game patches.

What beats what is hand-written below (FAMILIES[...]['beats'] and OPENING_VS). It is the
standard rock-paper-scissors of the game, which hasn't changed in years. The result is a
reasonable plan, not a pro build order: it can't see maps, eco bonuses or player skill.
"""
import re

from manager.data_manager import _is_available
from manager.insights import NOT_NEEDED_FOR_FULL, UNIT_TYPE_TECHS

FEUDAL, CASTLE, IMPERIAL = 2, 3, 4
AGE_WORDS = {'dark': 1, 'feudal': FEUDAL, 'castle': CASTLE, 'imperial': IMPERIAL}

# Army types. 'units' are base units of lines that fill the role; the civ gets the best
# one it has. 'keywords' find civ bonuses about the army type. 'beats' is what it
# counters.
FAMILIES = {
    'scouts': {'units': ['Scout Cavalry'], 'trash': True,
               'keywords': ['scout', 'light cavalry', 'hussar', 'cavalry', 'mounted', 'stable'],
               'beats': {'monks', 'siege', 'skirms', 'hand_cannon'}},
    'knights': {'units': ['Knight', 'Steppe Lancer'],
                'keywords': ['knight', 'cavalier', 'paladin', 'cavalry', 'mounted', 'stable',
                             'steppe lancer'],
                'beats': {'archers', 'skirms', 'cav_archers', 'siege', 'hand_cannon'}},
    'camels': {'units': ['Camel Rider'], 'keywords': ['camel', 'mounted'],
               'beats': {'knights', 'scouts', 'cav_archers', 'elephants'}},
    'elephants': {'units': ['Battle Elephant'], 'keywords': ['elephant'],
                  'beats': {'champions', 'eagles', 'knights', 'scouts'}},
    'archers': {'units': ['Archer'],
                'keywords': ['foot archer', 'archer', 'crossbow', 'arbalest', 'archery range'],
                'beats': {'champions', 'halbs', 'camels', 'monks'}},
    'skirms': {'units': ['Skirmisher'], 'trash': True,
               'keywords': ['skirmisher', 'archery range'],
               'beats': {'archers', 'cav_archers', 'halbs'}},
    'cav_archers': {'units': ['Cavalry Archer', 'Elephant Archer'],
                    'keywords': ['cavalry archer', 'mounted archer', 'horse archer', 'mounted'],
                    'beats': {'champions', 'halbs', 'camels', 'elephants'}},
    'champions': {'units': ['Militia'],
                  'keywords': ['infantry', 'militia', 'swordsm', 'champion', 'man-at-arms',
                               'barracks'],
                  'beats': {'eagles', 'halbs', 'skirms', 'scouts', 'camels'}},
    'halbs': {'units': ['Spearman'], 'trash': True,
              'keywords': ['spear', 'pike', 'halberd', 'infantry', 'barracks'],
              'beats': {'knights', 'scouts', 'camels', 'elephants'}},
    'eagles': {'units': ['Eagle Scout'], 'keywords': ['eagle'],
               'beats': {'archers', 'monks', 'siege', 'skirms', 'cav_archers', 'hand_cannon'}},
    'hand_cannon': {'units': ['Hand Cannoneer'], 'keywords': ['gunpowder', 'hand cannon'],
                    'beats': {'champions', 'halbs', 'eagles'}},
    'monks': {'units': ['Monk'], 'keywords': ['monk', 'monaster', 'relic'],
              'beats': {'knights', 'elephants', 'camels'}},
}
# Not a main army in a fight: support, trash or healing
NOT_CORE = {'scouts', 'skirms', 'halbs', 'monks'}

# Civ type words ("Cavalry and Naval civilization") -> army types and weight
CIV_TYPE_FAMILIES = {
    'cavalry archer': {'cav_archers': 3},
    'foot archer': {'archers': 3, 'skirms': 1},
    'cavalry': {'knights': 3, 'scouts': 2, 'camels': 1},
    'camel': {'camels': 3},
    'archer': {'archers': 3, 'skirms': 1},
    'infantry': {'champions': 3, 'eagles': 3, 'halbs': 1.5},
    'elephant': {'elephants': 3},
    'gunpowder': {'hand_cannon': 3},
    'monk': {'monks': 3},
    'counter-units': {'skirms': 1.5, 'halbs': 1.5, 'camels': 1.5},
}

# How the base unit's classification maps unique units to an army type
CLASS_FAMILY = {'Archer': 'archers', 'Cavalry': 'knights', 'Infantry': 'champions',
                'Cavalry Archer': 'cav_archers', 'Camel': 'camels', 'Elephant': 'elephants',
                'Gunpowder': 'hand_cannon'}
# Words in a unique unit's "strong vs" / "weak vs" help text -> army types
HELP_TEXT_WORDS = [
    ('archery unit', {'archers', 'skirms', 'cav_archers'}),
    ('ranged', {'archers', 'skirms', 'cav_archers', 'hand_cannon'}),
    ('mounted archer', {'cav_archers'}), ('cavalry archer', {'cav_archers'}),
    ('foot archer', {'archers'}), ('skirmisher', {'skirms'}),
    ('spearman', {'halbs'}), ('pike', {'halbs'}), ('militia', {'champions'}),
    ('camel', {'camels'}), ('mounted unit', {'knights', 'scouts', 'camels'}),
    ('cavalry', {'knights', 'scouts'}), ('infantry', {'champions', 'halbs', 'eagles'}),
    ('eagle', {'eagles'}), ('elephant', {'elephants'}), ('monk', {'monks'}),
    ('siege', {'siege'}), ('gunner', {'hand_cannon'}), ('gunpowder', {'hand_cannon'}),
]


def _help_families(texts):
    families = set()
    for text in texts:
        low = text.lower()
        for word, matched in HELP_TEXT_WORDS:
            if word in low:
                families |= matched
                low = low.replace(word, ' ')   # 'cavalry archer' shouldn't also count as cavalry
    return families


# Feudal openings: how one fares against another (positive = good for the first one)
OPENINGS = {
    'scouts': 'Scouts',
    'archers': 'Archers',
    'maa': 'Men-at-Arms into Archers',
    'eagles': 'Eagle Scouts',
    'fast_castle': 'Fast Castle',
}
OPENING_VS = {
    'scouts': {'archers': 1, 'maa': -0.5, 'eagles': -2, 'fast_castle': 1},
    'archers': {'scouts': 0.5, 'maa': 1.5, 'eagles': -2, 'fast_castle': 1},
    'maa': {'scouts': 0.5, 'archers': -1, 'eagles': 2, 'fast_castle': 1.5},
    'eagles': {'scouts': 1.5, 'archers': 1.5, 'maa': -1.5, 'fast_castle': 1},
    'fast_castle': {'scouts': -0.5, 'archers': -1, 'maa': -1.5, 'eagles': -0.5},
}
OPENING_WHY = {
    ('scouts', 'archers'): "Scouts punish an archer opening: raid their workers, archers can't chase",
    ('scouts', 'maa'): "Their Men-at-Arms beat Scouts in a fight: raid around them",
    ('scouts', 'eagles'): "Eagle Scouts beat Scouts",
    ('scouts', 'fast_castle'): "Scouts punish a Fast Castle before Knights come out",
    ('archers', 'scouts'): "Massed archers (with a few Spearmen) hold off Scouts",
    ('archers', 'maa'): "Archers beat Men-at-Arms",
    ('archers', 'eagles'): "Eagle Scouts beat archers: careful",
    ('archers', 'fast_castle'): "Archer pressure punishes a Fast Castle",
    ('maa', 'scouts'): "Men-at-Arms win fights vs Scouts and delay their eco",
    ('maa', 'archers'): "Their archers beat Men-at-Arms: get your own archers up fast",
    ('maa', 'eagles'): "Men-at-Arms beat Eagle Scouts",
    ('maa', 'fast_castle'): "An early Men-at-Arms rush punishes a Fast Castle",
    ('eagles', 'scouts'): "Eagle Scouts beat Scouts",
    ('eagles', 'archers'): "Eagle Scouts beat archers",
    ('eagles', 'maa'): "Their Men-at-Arms beat Eagle Scouts: wait for numbers",
    ('eagles', 'fast_castle'): "Eagles punish a Fast Castle",
    ('fast_castle', 'scouts'): "Their Scouts will raid you: wall and keep a few Spearmen",
    ('fast_castle', 'archers'): "Their archers will pressure you: wall and add Skirmishers",
    ('fast_castle', 'maa'): "Expect Men-at-Arms: wall and get Loom",
    ('fast_castle', 'eagles'): "Expect Eagles: wall and add Militia",
}
# The map type shifts the openings: open maps reward early aggression, closed maps (walls,
# forest) make a Fast Castle or a boom safe. Added to the opening scores.
MAP_OPENING = {
    'open': {'scouts': 1.0, 'archers': 0.5, 'maa': 0.5, 'eagles': 0.5, 'fast_castle': -1.5},
    'hybrid': {},
    'closed': {'scouts': -1.0, 'archers': -0.5, 'maa': -1.0, 'eagles': -0.5, 'fast_castle': 3.5},
}
MAP_TIPS = {
    'open': "Open map: expect early pressure, scout them and keep your woodlines safe",
    'hybrid': "Hybrid map: wall the open side, then take map control",
    'closed': "Closed map: you're protected early, so boom and win the late game",
}
WATER_TIPS = {
    1: "Some water: a Dock and a few Galleys win the fish and protect your shore",
    2: "Water map: win the sea first with Galleys and Fire Ships, then land your army",
}
# Standard ship lines, by base unit
NAVY_LINES = ['Galley', 'Fire Galley', 'Demolition Raft', 'Cannon Galleon']
# Castle Age armies that follow on from each opening
OPENING_FOLLOW = {'scouts': {'knights', 'camels'}, 'archers': {'archers', 'cav_archers'},
                  'maa': {'archers', 'champions'}, 'eagles': {'eagles'}}
# What to add when the enemy goes for an opening
OPENING_ANSWER = {
    'scouts': 'add Spearmen and keep villagers close',
    'archers': 'add Skirmishers',
    'maa': 'add archers and wall',
    'eagles': 'add Men-at-Arms, archers do little',
    'fast_castle': 'hit them hard before Castle Age',
}


def plural(name):
    """Crossbowman -> Crossbowmen, Knight -> Knights, Hussar -> Hussars."""
    if name.endswith('man'):
        return name[:-3] + 'men'
    if name.endswith(('s', 'x', 'Cavalry')):
        return name
    return name + 's'


def _counters(a, b):
    """Does army a counter army b? A unique unit's own help text ("strong vs Ranged
    Soldiers") wins over the general rule for its army type."""
    if b['family'] in a['strong'] or a['family'] in b['weak']:
        return True
    if a['family'] in b['strong'] or b['family'] in a['weak']:
        return False
    return b['family'] in a['beats']


def _beats(a, b):
    """+1 if army a counters army b, -1 if b counters a, else 0."""
    return _counters(a, b) - _counters(b, a)


class GamePlanner:
    def __init__(self, data_manager, insights):
        self.dm = data_manager
        self.insights = insights

    # ------------------------------------------------------------------
    # Civ profile
    # ------------------------------------------------------------------

    def _bonus_lines(self, civ):
        """[(text, first age it applies)] from civ bonuses and unique techs."""
        parsed = self.dm.get_civ_parsed_info(civ) or {}
        merged = []
        for line in parsed.get('bonuses', []):
            # the parser splits "in Dark/Feudal/Castle/" + "Imperial Age" over two lines
            if merged and merged[-1].endswith('/'):
                merged[-1] += line
            else:
                merged.append(line)
        lines = []
        for text in merged:
            ages = [age for word, age in AGE_WORDS.items() if word in text.lower()]
            lines.append((text, min(ages) if ages else 1))
        for index, text in enumerate(parsed.get('unique_techs', [])[:2]):
            lines.append((text, CASTLE + index))
        return lines

    @staticmethod
    def _mentions(text, family, extra=()):
        low = text.lower()
        if family != 'cav_archers':
            low = re.sub(r'(cavalry|mounted|horse) archers?', ' ', low)
        if family != 'eagles':
            low = re.sub(r'eagle (scout|warrior)s?|camel scouts?', ' ', low)
        if family not in ('scouts', 'knights'):
            low = re.sub(r'scout cavalry', ' ', low)
        return any(re.search(r'\b' + re.escape(k), low) for k in list(FAMILIES[family]['keywords']) + list(extra))

    def _civ_type_weight(self, civ_type, family):
        low = (civ_type or '').lower().replace(' civilization', '')
        weight = 0
        for part in re.split(r'\s+and\s+', low):
            weight = max(weight, CIV_TYPE_FAMILIES.get(part.strip(), {}).get(family, 0))
        return weight

    def _age(self, uid, civ):
        item = self.dm._snapshot.tree_units.get(str(uid), {}).get(civ)
        return (item or {}).get('age_id') or IMPERIAL

    def _line(self, uid, civ, age):
        """Best step of a unit line a civ has by an age, and what it misses then."""
        steps = self.dm.get_upgrade_line(uid, civ)
        have = [s for s in steps if s['available'] and self._age(s['id'], civ) <= age]
        if not have:
            return None
        missing_units = [s['name'] for s in steps
                         if s['in_tree'] and not s['available'] and self._age(s['id'], civ) <= age]
        best = have[-1]
        techs = self.dm._snapshot.tree_techs.get(civ, {})
        missing_techs = []
        for tech in UNIT_TYPE_TECHS.get(self.insights.classification(best['id']), []):
            item = techs.get(tech.lower())
            if (tech not in NOT_NEEDED_FOR_FULL and item and not _is_available(item)
                    and (item.get('age_id') or IMPERIAL) <= age):
                missing_techs.append(tech)
        return {'name': best['name'], 'id': best['id'], 'missing_units': missing_units,
                'missing_techs': missing_techs}

    def _score(self, civ, info, family, line, age, extra_keywords=()):
        """Strength of a civ with one army at an age, with the reasons."""
        score, reasons = 4.0, []
        penalty = 1.5 * len(line['missing_units']) + len(line['missing_techs'])
        score -= min(penalty, 4)
        weight = self._civ_type_weight(info.get('civ_type'), family)
        if weight:
            score += weight
            reasons.append(info['civ_type'])
        hits = [text for text, first in self._bonus_lines(civ)
                if first <= age and self._mentions(text, family, extra_keywords)]
        score += min(1.5 * len(hits), 4.5)
        reasons += hits
        if age == IMPERIAL and penalty == 0:
            reasons.append('fully upgraded')
        return score, reasons

    def profile(self, civ):
        """{age: [army]} for every army a civ can field, strongest first (cached)."""
        civ = self.dm._civ_key(civ)
        cache = self.insights._cache().setdefault('gameplan_profiles', {})
        if civ in cache:
            return cache[civ]
        info = self.dm.get_civ_parsed_info(civ) or {}
        index = self.dm._snapshot.indexes['Unit']
        profile = {}
        for age in (FEUDAL, CASTLE, IMPERIAL):
            armies = []
            for family, spec in FAMILIES.items():
                options = []
                for unit in spec['units']:
                    entry = index.get(unit.lower())
                    line = self._line(entry[1], civ, age) if entry else None
                    if line:
                        score, reasons = self._score(civ, info, family, line, age)
                        options.append((score, line, reasons))
                if family == 'monks' and options and age == IMPERIAL:
                    status = self.dm.get_civ_tech_status(civ, UNIT_TYPE_TECHS['Monk'])
                    missing = [t for t, ok in status.items() if ok is False]
                    score, line, reasons = options[0]
                    options[0] = (score - 0.5 * len(missing), line, reasons)
                if options:
                    score, line, reasons = max(options, key=lambda o: o[0])
                    armies.append(self._army(family, line, score, reasons))
            if age >= CASTLE:
                armies += self._unique_armies(civ, info, age, armies)
            armies.sort(key=lambda a: -a['score'])
            profile[age] = armies
        cache[civ] = profile
        return profile

    @staticmethod
    def _army(family, line, score, reasons, unique=False, strong=(), weak=()):
        return {'family': family, 'name': line['name'], 'score': score, 'reasons': reasons,
                'missing': line['missing_units'] + line['missing_techs'], 'unique': unique,
                'beats': FAMILIES.get(family, {}).get('beats', set()),
                'strong': set(strong) - {family}, 'weak': set(weak) - {family}}

    def _unique_armies(self, civ, info, age, armies):
        regular = {a['name'] for a in armies}
        lines = self.insights.civ_lines(civ)
        in_lines = {s['name'] for root in lines for s in self.dm.get_upgrade_line(root, civ)}
        index = self.dm._snapshot.indexes['Unit']
        result = []
        for entry in info.get('unique_units', []):
            for name in re.findall(r'([^,(]+?)\s*\(', entry) or [entry]:
                name = name.strip()
                found = index.get(name.lower())
                if not found or name in regular or name in in_lines:
                    continue
                unit = self.dm.get_unit_data(found[0]) or {}
                family = CLASS_FAMILY.get(unit.get('Counter_Info', {}).get('classification'))
                if not family:
                    continue
                line = self._line(found[1], civ, age)
                if not line:
                    continue
                stem = name.lower().split()[-1].rstrip('s')
                score, reasons = self._score(civ, info, family, line, age, extra_keywords=[stem])
                # unique units come from Castles: slower to mass in Castle Age, strong later
                score += 2 if age == IMPERIAL else 0
                described = unit.get('Description_Info', {})
                result.append(self._army(family, line, score, ['unique unit'] + reasons, unique=True,
                                         strong=_help_families(described.get('strong_vs', [])),
                                         weak=_help_families(described.get('weak_vs', []))))
        return result

    # ------------------------------------------------------------------
    # Plan
    # ------------------------------------------------------------------

    def _openings(self, civ):
        """{opening: (score, army or None)} for the Feudal Age."""
        profile = self.profile(civ)
        feudal = {a['family']: a for a in profile[FEUDAL]}
        castle = {a['family']: a for a in profile[CASTLE] if not a['unique']}
        result = {}
        for key, family in (('scouts', 'scouts'), ('archers', 'archers'), ('eagles', 'eagles')):
            if family in feudal:
                follow = castle.get('knights' if family == 'scouts' else family)
                bonus = 0.25 * follow['score'] if follow else 0
                result[key] = (feudal[family]['score'] + bonus, feudal[family])
        if 'champions' in feudal and 'archers' in feudal:
            score = 0.6 * feudal['champions']['score'] + 0.4 * feudal['archers']['score']
            result['maa'] = (score, feudal['champions'])
        # Fast Castle pays off for armies that only exist from Castle Age on
        castle_only = [a for a in profile[CASTLE] if not a['unique']
                       and a['family'] in ('knights', 'camels', 'elephants', 'cav_archers')]
        if castle_only:
            best = max(castle_only, key=lambda a: a['score'])
            result['fast_castle'] = (best['score'] - 3.5, best)
        return result

    @staticmethod
    def _map_openings(openings, map_profile):
        if not map_profile:
            return openings
        bonus = MAP_OPENING.get(map_profile['style'], {})
        return {k: (score + bonus.get(k, 0), army) for k, (score, army) in openings.items()}

    @staticmethod
    def map_tips(map_profile):
        if map_profile['water'] == 2:
            return [WATER_TIPS[2]]
        return [MAP_TIPS[map_profile['style']]] + ([WATER_TIPS[1]] if map_profile['water'] else [])

    def navy(self, civ):
        """{'core', 'support', 'missing'} for a civ's standard ships, or None without a navy."""
        index = self.dm._snapshot.indexes['Unit']
        lines = self.insights.civ_lines(civ)
        found = {}
        for base in NAVY_LINES:
            entry = index.get(base.lower())
            if entry and entry[1] in lines:
                found[base] = lines[entry[1]]
        if 'Galley' not in found:
            return None
        missing = []
        for status in found.values():
            missing += [m for m in status['missing_units'] + status['missing_techs'] if m not in missing]
        fire = found.get('Fire Galley')
        return {'core': found['Galley']['best'], 'support': fire['best'] if fire else None,
                'missing': missing}

    @staticmethod
    def _navy_text(navy):
        names = plural(navy['core']) + (f" + {plural(navy['support'])}" if navy['support'] else '')
        return names + (f" (no {', '.join(navy['missing'][:3])})" if navy['missing'] else ' (fully upgraded)')

    def _navy_opening(self, civ, enemy=None):
        mine = self.navy(civ)
        why = [f"Your navy: {self._navy_text(mine)}" if mine else "You have no real navy: hold the shore"]
        theirs = self.navy(enemy) if enemy else None
        if theirs:
            why.append(f"Their navy: {self._navy_text(theirs)}")
        return {'key': 'navy', 'label': 'Fishing Ships + Galleys and Fire Galleys', 'army': None, 'why': why,
                'enemy_label': 'Galleys', 'answer': None, 'enemy_alternatives': []}

    def map_plan(self, civ, map_profile):
        """A short plan for a civ on a map, without a known opponent:
        {'opening', 'castle', 'imperial': [names], 'navy', 'tips'}."""
        civ = self.dm._civ_key(civ)
        mine = self.profile(civ)
        openings = self._map_openings(self._openings(civ), map_profile)
        key = max(openings, key=lambda k: openings[k][0])
        army = openings[key][1]
        if key == 'fast_castle':
            castle = army
        else:
            closed = map_profile['style'] == 'closed'
            castle = self._pick_core(mine[CASTLE], [], OPENING_FOLLOW.get(key, set()),
                                     unique_penalty=1 if closed else 2)
        water = map_profile['water']
        return {
            'opening': 'Galleys and Fire Galleys' if water == 2 else self._opening_label(key, army),
            # a Fast Castle already names its Castle Age army
            'castle': plural(castle['name']) if castle and (key != 'fast_castle' or water == 2) else None,
            'imperial': [plural(a['name']) for a in self._top(mine[IMPERIAL], 2)],
            'navy': self._navy_text(self.navy(civ)) if water and self.navy(civ) else
            ('no real navy' if water else None),
            'tips': self.map_tips(map_profile),
        }

    def _pick_opening(self, mine, theirs, vs_weight=1.5):
        enemy_key = max(theirs, key=lambda k: theirs[k][0])
        scored = {k: v[0] + vs_weight * OPENING_VS.get(k, {}).get(enemy_key, 0) for k, v in mine.items()}
        return max(scored, key=scored.get), enemy_key

    @staticmethod
    def _opening_label(key, army):
        if key == 'fast_castle':
            return f"Fast Castle into {army['name']}s" if not army['name'].endswith('s') \
                else f"Fast Castle into {army['name']}"
        return OPENINGS[key]

    @staticmethod
    def _top(armies, count=2):
        return [a for a in armies if a['family'] not in NOT_CORE][:count]

    @staticmethod
    def _vs_score(army, enemy_top):
        weights = (1.0, 0.6)
        return sum(w * _beats(army, e) for w, e in zip(weights, enemy_top))

    def _pick_core(self, armies, enemy_top, prefer=(), unique_penalty=0):
        candidates = [a for a in armies if a['family'] not in NOT_CORE]
        if not candidates:
            return None

        def score(army):
            value = army['score'] + 3 * self._vs_score(army, enemy_top)
            if army['unique']:
                value -= unique_penalty
            elif army['family'] in prefer:
                value += 1.5
            return value
        return max(candidates, key=score)

    def _pick_support(self, armies, core, enemy_top):
        """The army that best covers what the enemy will use against the core."""
        threats = [e for e in enemy_top if _beats(e, core) > 0]
        best, best_value = None, 0
        for army in armies:
            if army['family'] == core['family']:
                continue
            covers = sum(_beats(army, t) > 0 for t in threats)
            value = 0.5 * army['score'] + 2.5 * covers + 2 * self._vs_score(army, enemy_top)
            if value > best_value:
                best, best_value = army, value
        return best

    def _siege(self, civ, enemy_core):
        index = self.dm._snapshot.indexes['Unit']
        if enemy_core and enemy_core['family'] in ('archers', 'skirms', 'champions', 'halbs',
                                                   'hand_cannon', 'eagles', 'cav_archers'):
            line = self._line(index['mangonel'][1], civ, IMPERIAL) if 'mangonel' in index else None
            if line:
                return f"{plural(line['name'])} vs their massed {plural(enemy_core['name'])}"
        bombard = self._line(index['bombard cannon'][1], civ, IMPERIAL) if 'bombard cannon' in index else None
        if bombard:
            return f"{plural(bombard['name'])} and Trebuchets to break Castles"
        ram = self._line(index['battering ram'][1], civ, IMPERIAL) if 'battering ram' in index else None
        return f"{plural(ram['name'])} and Trebuchets to break Castles" if ram else "Trebuchets to break Castles"

    def plan(self, civ, enemy, map_profile=None):
        """Opening, Castle Age transition and Imperial army for civ against enemy, on a map
        profile from MapPicker.profile_for when given."""
        civ, enemy = self.dm._civ_key(civ), self.dm._civ_key(enemy)
        mine, theirs = self.profile(civ), self.profile(enemy)

        my_openings = self._map_openings(self._openings(civ), map_profile)
        their_openings = self._map_openings(self._openings(enemy), map_profile)
        # on closed maps the Feudal fights matter less: walls and forest stop most pressure
        closed = bool(map_profile) and map_profile['style'] == 'closed'
        opening, enemy_opening = self._pick_opening(my_openings, their_openings, 0.4 if closed else 1.5)
        their_opening_army = their_openings[enemy_opening][1]
        open_army = my_openings[opening][1]
        open_why = [r for r in open_army['reasons'][:1]]
        if (opening, enemy_opening) in OPENING_WHY:
            open_why.append(OPENING_WHY[(opening, enemy_opening)])
        alternatives = sorted((k for k in their_openings if k != enemy_opening),
                              key=lambda k: -their_openings[k][0])[:1]

        # Castle Age: keep producing from the opening's building where it makes sense
        prefer = OPENING_FOLLOW.get(opening, set())
        their_castle = self._top(theirs[CASTLE])
        if opening == 'fast_castle':
            castle_core = open_army
        else:
            # a Castle Age unique unit needs a Castle first (less of a problem on closed maps)
            castle_core = self._pick_core(mine[CASTLE], their_castle, prefer, unique_penalty=1 if closed else 2)
        castle_support = self._pick_support(mine[CASTLE], castle_core, their_castle) if castle_core else None

        their_imp = self._top(theirs[IMPERIAL])
        imp_core = self._pick_core(mine[IMPERIAL], their_imp)
        imp_support = self._pick_support(mine[IMPERIAL], imp_core, their_imp) if imp_core else None
        chosen = {a['family'] for a in (imp_core, imp_support) if a}
        # trash units (no gold) only when they don't run into the enemy's main army
        trash = [a for a in mine[IMPERIAL] if FAMILIES.get(a['family'], {}).get('trash')
                 and a['family'] not in chosen and self._vs_score(a, their_imp) >= 0]
        trash = max(trash, key=lambda a: a['score'] + 2 * self._vs_score(a, their_imp), default=None)

        avoid = []
        for army in self._top(mine[IMPERIAL], 4):
            if army in (imp_core, imp_support):
                continue
            counter = next((e for e in their_imp if _beats(e, army) > 0), None)
            if counter:
                avoid.append({'name': army['name'], 'counter': counter['name']})

        opening_plan = {
            'key': opening, 'label': self._opening_label(opening, open_army),
            'army': open_army, 'why': open_why,
            'enemy_label': self._opening_label(enemy_opening, their_opening_army),
            'answer': OPENING_ANSWER.get(enemy_opening),
            'enemy_alternatives': [(self._opening_label(k, their_openings[k][1]),
                                    OPENING_ANSWER.get(k)) for k in alternatives],
        }
        if map_profile and map_profile['water'] == 2:
            opening_plan = self._navy_opening(civ, enemy)
        elif map_profile and map_profile['water'] == 1 and self.navy(civ):
            opening_plan['why'].append(f"Add a Dock: {self._navy_text(self.navy(civ))}")

        return {
            'civ': civ, 'enemy': enemy,
            'map': ({'name': map_profile['name'], 'tips': self.map_tips(map_profile)} if map_profile else None),
            'opening': opening_plan,
            'castle': {'core': castle_core, 'support': castle_support,
                       'why': self._why(castle_core, castle_support, their_castle),
                       'enemy': their_castle},
            'imperial': {'core': imp_core, 'support': imp_support, 'trash': trash,
                         'siege': self._siege(civ, their_imp[0] if their_imp else None),
                         'why': self._why(imp_core, imp_support, their_imp),
                         'enemy': their_imp, 'avoid': avoid[:2]},
        }

    @staticmethod
    def _why(core, support, enemy_top):
        if not core:
            return []
        why = []
        mine = plural(core['name'])
        if core['reasons']:
            # 'unique unit' alone says little: add the bonus that makes it good
            reasons = core['reasons'][:2] if core['unique'] else core['reasons'][:1]
            why.append(f"{mine}: {', '.join(reasons)}")
        beaten = [plural(e['name']) for e in enemy_top if _beats(core, e) > 0]
        if beaten:
            why.append(f"{mine} beat their {' and '.join(beaten)}")
        for threat in (e for e in enemy_top if _beats(e, core) > 0):
            if support and _beats(support, threat) > 0:
                why.append(f"{plural(support['name'])} handle their {plural(threat['name'])}, "
                           f"which counter your {mine}")
            else:
                why.append(f"Watch out: their {plural(threat['name'])} counter your {mine}")
        if core['missing']:
            why.append(f"{mine} miss {', '.join(core['missing'][:2])}")
        return why
