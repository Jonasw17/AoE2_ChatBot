"""
Learning helpers built on the tech trees and unit stats:

- fully upgraded unit lines per civ (?civ, ?matchup)
- counters a specific civ can actually build (?counter <unit> <civ>)
- a 1v1 calculator with blacksmith upgrades (?vs)
- civ-vs-civ matchups (?matchup)

Everything is computed from the aoe2techtree data, so it follows game patches. The only
hand-written values are the generic upgrade effects in UPGRADE_EFFECTS, which have been
stable for years; tests check that every name exists in the trees.
"""
import math
from collections import defaultdict

from manager.data_manager import _is_available

# Upgrades that matter for a unit type. Names are checked against the civ trees by the tests.
_ARCHER_ATTACK = ['Fletching', 'Bodkin Arrow', 'Bracer', 'Thumb Ring', 'Ballistics', 'Chemistry']
_ARCHER_ARMOR = ['Padded Archer Armor', 'Leather Archer Armor', 'Ring Archer Armor']
_MELEE_ATTACK = ['Forging', 'Iron Casting', 'Blast Furnace']
_CAV_ARMOR = ['Scale Barding Armor', 'Chain Barding Armor', 'Plate Barding Armor']
_INF_ARMOR = ['Scale Mail Armor', 'Chain Mail Armor', 'Plate Mail Armor']
UNIT_TYPE_TECHS = {
    'Archer': _ARCHER_ATTACK + _ARCHER_ARMOR + ['Conscription'],
    'Cavalry Archer': _ARCHER_ATTACK + _ARCHER_ARMOR + ['Parthian Tactics', 'Bloodlines',
                                                        'Husbandry', 'Conscription'],
    'Cavalry': _MELEE_ATTACK + _CAV_ARMOR + ['Bloodlines', 'Husbandry', 'Conscription'],
    'Camel': _MELEE_ATTACK + _CAV_ARMOR + ['Bloodlines', 'Husbandry', 'Conscription'],
    'Elephant': _MELEE_ATTACK + _CAV_ARMOR + ['Bloodlines', 'Husbandry', 'Conscription'],
    'Infantry': _MELEE_ATTACK + _INF_ARMOR + ['Squires', 'Arson', 'Conscription'],
    'Gunpowder': _ARCHER_ARMOR + ['Chemistry', 'Conscription'],
    'Siege': ['Siege Engineers', 'Chemistry'],
    'Monk': ['Redemption', 'Atonement', 'Sanctity', 'Fervor', 'Block Printing',
             'Illumination', 'Herbal Medicine', 'Theocracy'],
    'Ship': ['Careening', 'Dry Dock', 'Shipwright', 'Chemistry'],
}
# Not counted for "fully upgraded": they change training speed or building damage, not fights
NOT_NEEDED_FOR_FULL = {'Conscription', 'Arson'}

# Generic stat upgrades used by ?vs. melee/pierce = attack, *_armor = armor, hp = hit points.
UPGRADE_EFFECTS = {
    'Forging': {'melee': 1}, 'Iron Casting': {'melee': 1}, 'Blast Furnace': {'melee': 2},
    'Fletching': {'pierce': 1}, 'Bodkin Arrow': {'pierce': 1}, 'Bracer': {'pierce': 1},
    'Chemistry': {'pierce': 1},
    'Scale Mail Armor': {'melee_armor': 1, 'pierce_armor': 1},
    'Chain Mail Armor': {'melee_armor': 1, 'pierce_armor': 1},
    'Plate Mail Armor': {'melee_armor': 1, 'pierce_armor': 2},
    'Scale Barding Armor': {'melee_armor': 1, 'pierce_armor': 1},
    'Chain Barding Armor': {'melee_armor': 1, 'pierce_armor': 1},
    'Plate Barding Armor': {'melee_armor': 1, 'pierce_armor': 2},
    'Padded Archer Armor': {'melee_armor': 1, 'pierce_armor': 1},
    'Leather Archer Armor': {'melee_armor': 1, 'pierce_armor': 1},
    'Ring Archer Armor': {'melee_armor': 1, 'pierce_armor': 2},
    'Bloodlines': {'hp': 20},
}
MELEE, PIERCE = 4, 3

BUILDING_ORDER = ['Barracks', 'Archery Range', 'Stable', 'Siege Workshop', 'Castle', 'Dock']


def _total_cost(cost):
    return sum(v for v in (cost or {}).values() if isinstance(v, (int, float)))


class Insights:
    def __init__(self, data_manager):
        self.dm = data_manager

    # ------------------------------------------------------------------
    # Unit lines
    # ------------------------------------------------------------------

    def _cache(self):
        return self.dm._snapshot.cache

    def _unit_entry(self, unit_id):
        return self.dm._snapshot.main.get('data', {}).get('Unit', {}).get(str(unit_id), {})

    def classification(self, unit_id):
        name = self.dm._snapshot.id_names.get('Unit', {}).get(str(unit_id), '')
        return self.dm.get_unit_classification(self._unit_entry(unit_id), name or '')

    def military_lines(self):
        """{root unit id: building name} for every non-unique line that fights."""
        cache = self._cache()
        if 'military_lines' in cache:
            return cache['military_lines']
        lines = {}
        for uid, nodes in self.dm._snapshot.tree_units.items():
            kinds = {item.get('node_type') for item in nodes.values() if _is_available(item)}
            if not kinds or kinds <= {'UniqueUnit'}:
                continue
            entry = self._unit_entry(uid)
            if not entry or not (entry.get('Attack') or 0) > 0:
                continue
            if self.classification(uid) not in UNIT_TYPE_TECHS or self.classification(uid) == 'Monk':
                continue
            root = self.dm._line_root(uid)
            if root in lines:
                continue
            production = self.dm.get_unit_production(root) or {}
            lines[root] = production.get('building') or 'Other'
        cache['military_lines'] = lines
        return lines

    def line_status(self, root, civ):
        """How far a civ gets with one unit line.

        Returns None if the civ can't train the line at all, else
        {'best', 'missing_units', 'missing_techs', 'full', 'building', 'classification'}.
        """
        steps = self.dm.get_upgrade_line(root, civ)
        if not steps or not steps[0]['available']:
            return None
        available = [s for s in steps if s['available']]
        best = available[-1]
        classification = self.classification(best['id'])
        techs = [t for t in UNIT_TYPE_TECHS.get(classification, []) if t not in NOT_NEEDED_FOR_FULL]
        status = self.dm.get_civ_tech_status(civ, techs)
        missing_techs = [t for t, ok in status.items() if ok is False]
        # Steps that aren't in this civ's tree at all are other civs' exclusive upgrades
        missing_units = [s['name'] for s in steps if not s['available'] and s['in_tree']]
        return {
            'root': root,
            'best': best['name'],
            'best_id': best['id'],
            'missing_units': missing_units,
            'missing_techs': missing_techs,
            'full': not missing_units and not missing_techs,
            'building': self.military_lines().get(root, 'Other'),
            'classification': classification,
        }

    def civ_lines(self, civ):
        """{root: line_status} for every military line the civ can train (cached)."""
        civ = self.dm._civ_key(civ)
        if not civ:
            return {}
        cache = self._cache().setdefault('civ_lines', {})
        if civ not in cache:
            statuses = {}
            for root in self.military_lines():
                status = self.line_status(root, civ)
                if status:
                    statuses[root] = status
            cache[civ] = statuses
        return cache[civ]

    @staticmethod
    def _by_building(statuses):
        grouped = defaultdict(list)
        for status in statuses:
            grouped[status['building']].append(status)
        order = {b: i for i, b in enumerate(BUILDING_ORDER)}
        return sorted(grouped.items(), key=lambda kv: (order.get(kv[0], len(order)), kv[0]))

    def fully_upgraded(self, civ):
        """{'full': [(building, [unit names])], 'almost': [(name, missing)]} for a civ.

        'almost' lists lines missing exactly one thing (a last unit upgrade or one tech).
        """
        lines = self.civ_lines(civ)
        full = [s for s in lines.values() if s['full']]
        almost = [s for s in lines.values()
                  if not s['full'] and len(s['missing_units']) + len(s['missing_techs']) == 1]
        return {
            'full': [(building, [s['best'] for s in group]) for building, group in self._by_building(full)],
            'almost': [(s['best'], (s['missing_units'] + s['missing_techs'])[0])
                       for _, group in self._by_building(almost) for s in group],
        }

    # ------------------------------------------------------------------
    # Counters for one civ
    # ------------------------------------------------------------------

    def civ_counters(self, unit_name, civ):
        """Bonus-damage counters to a unit that this civ can build, best first.

        [{'line', 'best', 'bonus', 'status': line_status or None, 'unique'}]
        """
        civ = self.dm._civ_key(civ)
        nodes = self.dm._snapshot.tree_units
        sources = self.dm.get_bonus_damage_sources(unit_name)
        results = []
        for entry in sources:
            usable = [name for name in entry['members']
                      if _is_available(nodes.get(entry['ids'][name], {}).get(civ))]
            status = self.civ_lines(civ).get(entry['root_id'])
            results.append({
                'line': entry['name'],
                'best': usable[-1] if usable else None,
                'bonus': entry['bonus'][usable[-1]] if usable else entry['max'],
                'status': status,
                'unique': entry['unique'],
            })
        available = [r for r in results if r['best']]
        # Only mention missing lines many civs have (Camels yes, Eagles or Fire Lancers no)
        civ_count = len(self.dm._snapshot.trees) or 1
        missing = []
        for entry, result in zip(sources, results):
            if result['best'] or result['unique']:
                continue
            root_nodes = nodes.get(entry['root_id'], {})
            if sum(map(_is_available, root_nodes.values())) >= civ_count / 5:
                missing.append(result)
        return {'available': available, 'missing': missing}

    # ------------------------------------------------------------------
    # 1v1 calculator
    # ------------------------------------------------------------------

    def combat_stats(self, unit, civ=None):
        """Stats used for ?vs, with the civ's generic upgrades applied when a civ is given."""
        attacks = defaultdict(float)
        for item in unit.get('Attacks') or []:
            if isinstance(item, dict) and 'Class' in item:
                attacks[item['Class']] += item.get('Amount', 0)
        armor = {}
        for item in unit.get('Armours') or []:
            if isinstance(item, dict) and 'Class' in item:
                armor[item['Class']] = item.get('Amount', 0)
        stats = {
            'name': unit['name'],
            'civ': civ,
            'hp': unit.get('HP') or 0,
            'attacks': attacks,
            'armor': armor,
            'reload': unit.get('ReloadTime') or 0,
            'accuracy': (unit.get('AccuracyPercent') or 100) / 100,
            'range': unit.get('Range') or 0,
            'cost': unit.get('Cost') or {},
            'applied': [],
            'classification': unit.get('Counter_Info', {}).get('classification', 'Other'),
            'can_train': None,
        }
        if not civ:
            return stats

        nodes = self.dm._snapshot.tree_units.get(str(unit.get('Unit_Id')), {})
        stats['can_train'] = _is_available(nodes.get(self.dm._civ_key(civ)))
        techs = UNIT_TYPE_TECHS.get(stats['classification'], [])
        owned = self.dm.get_civ_tech_status(civ, [t for t in techs if t in UPGRADE_EFFECTS])
        melee = attacks.get(MELEE, 0) > 0
        pierce = attacks.get(PIERCE, 0) > 0 and stats['classification'] != 'Gunpowder'
        for tech, ok in owned.items():
            if not ok:
                continue
            effect = UPGRADE_EFFECTS[tech]
            changed = False
            if effect.get('melee') and melee:
                attacks[MELEE] += effect['melee']
                changed = True
            if effect.get('pierce') and pierce:
                attacks[PIERCE] += effect['pierce']
                changed = True
            if effect.get('melee_armor'):
                armor[MELEE] = armor.get(MELEE, 0) + effect['melee_armor']
                armor[PIERCE] = armor.get(PIERCE, 0) + effect['pierce_armor']
                changed = True
            if effect.get('hp'):
                stats['hp'] += effect['hp']
                changed = True
            if changed:
                stats['applied'].append(tech)
        return stats

    @staticmethod
    def damage_per_hit(attacker, defender):
        """AoE2 damage: sum over attack classes the defender has armor in of
        max(0, attack - armor), at least 1. 0 if the unit can't attack."""
        if not attacker['attacks'] or attacker['reload'] <= 0:
            return 0
        total = sum(max(0, amount - defender['armor'][cls])
                    for cls, amount in attacker['attacks'].items() if cls in defender['armor'])
        return max(1, total)

    def duel(self, a, b):
        """Hits and seconds for each side to kill the other, the 1v1 winner, and a
        cost-adjusted ratio (>1 means A wins for equal resources, ignoring micro)."""
        def side(attacker, defender):
            damage = self.damage_per_hit(attacker, defender)
            if damage <= 0:
                return {'damage': 0, 'hits': None, 'time': math.inf}
            hits = math.ceil(defender['hp'] / damage)
            expected_hits = hits / attacker['accuracy'] if attacker['accuracy'] > 0 else math.inf
            return {'damage': damage, 'hits': hits, 'expected_hits': expected_hits,
                    'time': expected_hits * attacker['reload']}

        a_kills_b, b_kills_a = side(a, b), side(b, a)
        if a_kills_b['time'] < b_kills_a['time']:
            winner = 'a'
        elif b_kills_a['time'] < a_kills_b['time']:
            winner = 'b'
        else:
            winner = None

        result = {'a_kills_b': a_kills_b, 'b_kills_a': b_kills_a, 'winner': winner}
        if winner:
            w, l = (a, b) if winner == 'a' else (b, a)
            w_kill, l_kill = (a_kills_b, b_kills_a) if winner == 'a' else (b_kills_a, a_kills_b)
            loser_dps_hits = w_kill['time'] / l['reload'] * l['accuracy'] if l['reload'] else 0
            result['winner_hp_left'] = max(0, round(w['hp'] - math.floor(loser_dps_hits) * l_kill['damage']))

        cost_a, cost_b = _total_cost(a['cost']), _total_cost(b['cost'])
        if cost_a and cost_b and math.isfinite(a_kills_b['time']) and a_kills_b['time'] > 0:
            if math.isfinite(b_kills_a['time']):
                result['value_ratio'] = (b_kills_a['time'] / a_kills_b['time']) * (cost_b / cost_a)
            else:
                result['value_ratio'] = math.inf
        elif cost_a and cost_b and math.isfinite(b_kills_a['time']):
            result['value_ratio'] = 0.0
        result['cost_a'], result['cost_b'] = cost_a, cost_b
        return result

    # ------------------------------------------------------------------
    # Civ vs civ
    # ------------------------------------------------------------------

    def matchup(self, civ1, civ2):
        """Lines only one of the two civs fully upgrades (with what the other lacks), and the
        key upgrades one has and the other doesn't."""
        lines1, lines2 = self.civ_lines(civ1), self.civ_lines(civ2)

        def gaps(status):
            # a missing unit upgrade weighs more than a missing tech
            return 2 * len(status['missing_units']) + len(status['missing_techs'])

        def edge(mine, theirs):
            result = []
            for root, status in mine.items():
                if gaps(status) > 1:     # only lines that are (nearly) fully upgraded
                    continue
                other = theirs.get(root)
                if other is not None and gaps(other) <= gaps(status):
                    continue
                if other is None:
                    why = "can't train it"
                else:
                    why = 'no ' + ', '.join((other['missing_units'] + other['missing_techs'])[:3])
                result.append({'best': status['best'], 'building': status['building'], 'other': why,
                               'full': status['full'],
                               'missing': (status['missing_units'] + status['missing_techs'])[:1]})
            order = {b: i for i, b in enumerate(BUILDING_ORDER)}
            return sorted(result, key=lambda r: (order.get(r['building'], len(order)), r['best']))

        skip = NOT_NEEDED_FOR_FULL | set(UNIT_TYPE_TECHS['Monk'])
        key_techs = sorted({t for techs in UNIT_TYPE_TECHS.values() for t in techs if t not in skip})
        status1 = self.dm.get_civ_tech_status(civ1, key_techs)
        status2 = self.dm.get_civ_tech_status(civ2, key_techs)
        return {
            'civ1_edge': edge(lines1, lines2),
            'civ2_edge': edge(lines2, lines1),
            'civ1_lacks': [t for t in key_techs if status1.get(t) is False and status2.get(t)],
            'civ2_lacks': [t for t in key_techs if status2.get(t) is False and status1.get(t)],
        }
