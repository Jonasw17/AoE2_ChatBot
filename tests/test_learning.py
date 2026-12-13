"""?vs, ?matchup, fully upgraded lines, civ counters, ?quiz and ?lastgame."""
import random

import pytest

from bot.learn_formatting import (lastgame_embed, matchup_embed, quiz_question_embed,
                                  quiz_result_embed, quiz_stats_embed, vs_embed)
from bot.formatting import civ_embed, counter_embed
from manager.gameplan import FAMILIES, OPENING_VS, OPENING_WHY, OPENINGS, plural
from manager.insights import UNIT_TYPE_TECHS, UPGRADE_EFFECTS, Insights
from manager.players import PlayerLookup
from manager.quiz import CATEGORIES, INTERVALS, WRONG_RETRY, ProgressStore, Quiz


def _embed_size(embed):
    data = embed.to_dict()
    total = len(data.get('title', '')) + len(data.get('description', ''))
    total += len(data.get('footer', {}).get('text', ''))
    for field in data.get('fields', []):
        assert len(field['name']) <= 256 and len(field['value']) <= 1024, field['name']
        total += len(field['name']) + len(field['value'])
    return total


# ---------------- offline ----------------

def _stats(name, hp, attacks, armor, reload, cost, accuracy=1.0, rng=0):
    return {'name': name, 'civ': None, 'hp': hp, 'attacks': attacks, 'armor': armor,
            'reload': reload, 'accuracy': accuracy, 'range': rng, 'cost': cost,
            'applied': [], 'classification': 'Other', 'can_train': None}


def test_duel_math():
    knight = _stats('Knight', 100, {4: 10, 39: -3}, {4: 2, 3: 2, 8: 0}, 1.8, {'Food': 60, 'Gold': 75})
    halb = _stats('Halberdier', 60, {4: 6, 8: 32, 5: 28}, {4: 0, 3: 0, 27: 0, 1: 0}, 3.0,
                  {'Food': 35, 'Wood': 25})
    insights = Insights(data_manager=None)
    assert insights.damage_per_hit(knight, halb) == 10
    assert insights.damage_per_hit(halb, knight) == 36   # 6 - 2 melee armor + 32 vs cavalry
    duel = insights.duel(knight, halb)
    assert duel['a_kills_b']['hits'] == 6 and duel['b_kills_a']['hits'] == 3
    assert duel['winner'] == 'b'
    assert duel['winner_hp_left'] == 10
    assert duel['value_ratio'] < 1    # halberdiers are the cost-effective side

    monk = _stats('Monk', 30, {}, {4: 0, 3: 0}, 1.6, {'Gold': 100})
    duel = insights.duel(monk, knight)
    assert duel['a_kills_b']['damage'] == 0 and duel['winner'] == 'b' and duel['value_ratio'] == 0


def test_minimum_damage_is_one():
    weak = _stats('Weak', 10, {4: 1}, {4: 0, 3: 0}, 1, {'Food': 10})
    tank = _stats('Tank', 10, {4: 1}, {4: 50, 3: 50}, 1, {'Food': 10})
    assert Insights(None).damage_per_hit(weak, tank) == 1


def test_progress_store_leitner(tmp_path):
    store = ProgressStore(tmp_path / 'q.sqlite3')
    assert store.record('u', 'uu:Britons', True, now=1000) == 1
    assert store.due_keys('u', {'uu'}, now=1000 + INTERVALS[1] - 1) == []
    assert store.due_keys('u', {'uu'}, now=1000 + INTERVALS[1]) == ['uu:Britons']
    assert store.record('u', 'uu:Britons', True, now=2000) == 2
    assert store.record('u', 'uu:Britons', False, now=3000) == 0
    assert store.due_keys('u', {'uu'}, now=3000 + WRONG_RETRY) == ['uu:Britons']
    assert store.due_keys('u', {'bonus'}, now=10 ** 10) == []
    assert store.due_keys('someone else', {'uu'}, now=10 ** 10) == []
    [(key, box, right, wrong)] = store.stats('u')
    assert (key, box, right, wrong) == ('uu:Britons', 0, 2, 1)


def test_player_summary_and_profile_choice():
    match = {
        'matchId': 5, 'mapName': 'Arabia', 'leaderboardName': '1v1 Random Map', 'speedFactor': 1.7,
        'started': '2026-12-07T15:00:00.000Z', 'finished': '2026-12-07T15:20:00.000Z',
        'teams': [
            {'players': [{'profileId': 1, 'name': 'Me', 'civName': 'Britons', 'rating': 1500,
                          'ratingDiff': 12, 'won': True}]},
            {'players': [{'profileId': 2, 'name': 'Them', 'civName': 'Franks', 'rating': 1490,
                          'ratingDiff': -12, 'won': False}]},
        ],
    }
    summary = PlayerLookup.summarize(match, 1)
    assert summary['me']['civ'] == 'Britons' and summary['me']['won']
    assert summary['duration_ingame'] == pytest.approx(20 * 60 * 1.7)
    assert summary['url'].endswith('/matches/5')
    embed = lastgame_embed(summary, {'name': 'Me'}, PlayerLookup.profile_url(1))
    assert 'Victory' in embed.title
    assert '?matchup britons franks' in embed.footer.text

    class FakeResponse:
        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            pass

        def json(self):
            return self.data

    class FakeSession:
        headers = {}

        def get(self, url, params, timeout):
            return FakeResponse({'profiles': [
                {'profileId': 10, 'name': 'Viper fan', 'games': '9000', 'verified': False},
                {'profileId': 11, 'name': 'TheViper', 'games': '100', 'verified': False},
                {'profileId': 12, 'name': 'theviper', 'games': '11000', 'verified': True},
            ]})

    lookup = PlayerLookup(session=FakeSession())
    assert lookup.find_profile('TheViper')['profileId'] == 12      # exact name, verified wins
    assert lookup.find_profile('12345')['profileId'] == 12345       # ids are taken as-is
    assert FakeSession.headers['User-Agent'] == 'aoe2-discord-bot'


# ---------------- live data ----------------



@pytest.mark.network
def test_upgrade_effect_names_exist_in_trees(live_dm):
    tree_techs = set()
    for techs in live_dm._snapshot.tree_techs.values():
        tree_techs |= set(techs)
    for name in UPGRADE_EFFECTS:
        assert name.lower() in tree_techs, name
        assert any(name in techs for techs in UNIT_TYPE_TECHS.values()), name


@pytest.mark.network
def test_every_civ_has_fully_upgraded_lines(live_retriever):
    civs = live_retriever.get_all_civs()
    with_full = 0
    for civ in civs:
        upgraded = live_retriever.insights.fully_upgraded(civ)
        names = [unit for _, units in upgraded['full'] for unit in units]
        # some civs (Gurjaras) lack a key tech in every line, but then they're close in several
        assert names or len(upgraded['almost']) >= 3, civ
        with_full += bool(names)
        info = live_retriever.get_civ_info(civ)
        for compact in (False, True):
            assert _embed_size(civ_embed(info, '?', compact=compact)) <= 6000, civ
    assert with_full >= 0.8 * len(civs)


@pytest.mark.network
def test_exclusive_upgrades_are_not_missing(live_retriever):
    # Imperial Skirmisher is one civ's upgrade; nobody else "misses" it
    lines = live_retriever.insights.civ_lines('Britons')
    for status in lines.values():
        assert 'Imperial Skirmisher' not in status['missing_units']
        assert 'Houfnice' not in status['missing_units']
    report = live_retriever.get_unit_report('elite skirmisher britons')
    names = [s['name'] for s in report['Upgrade_Line'] if s.get('in_tree') is not False]
    assert 'Imperial Skirmisher' not in names


@pytest.mark.network
def test_known_fully_upgraded_facts(live_retriever):
    britons = live_retriever.insights.fully_upgraded('Britons')
    full = {unit for _, units in britons['full'] for unit in units}
    assert 'Halberdier' in full
    assert 'Paladin' not in full


@pytest.mark.network
def test_civ_counters(live_retriever):
    report = live_retriever.get_counter_report('knight britons')
    assert report['Civ']['name'] == 'Britons'
    best = [e['best'] for e in report['Civ_Counters']['available']]
    assert 'Halberdier' in best
    assert any('Camel' in e['line'] for e in report['Civ_Counters']['missing'])
    for civ in live_retriever.get_all_civs():
        for unit in ('knight', 'arbalester', 'mangonel'):
            report = live_retriever.get_counter_report(f'{unit} {civ}')
            assert report and report.get('Civ', {}).get('name') == civ, (unit, civ)
            assert _embed_size(counter_embed(report)) <= 6000


@pytest.mark.network
@pytest.mark.parametrize('query, a, civ_a, b, civ_b', [
    ('knight halberdier', 'Knight', None, 'Halberdier', None),
    ('knight vs halberdier', 'Knight', None, 'Halberdier', None),
    ('paladin franks halberdier britons', 'Paladin', 'Franks', 'Halberdier', 'Britons'),
    ('paladin franks vs halberdier britons', 'Paladin', 'Franks', 'Halberdier', 'Britons'),
    ('hca, skirms', 'Heavy Cavalry Archer', None, 'Skirmisher', None),
    ('elite skirmisher arbalester', 'Elite Skirmisher', None, 'Arbalester', None),
    ('teutonic knight vs champion', 'Teutonic Knight', None, 'Champion', None),
])
def test_parse_vs(live_retriever, query, a, civ_a, b, civ_b):
    assert live_retriever.parse_vs(query) == ((a, civ_a), (b, civ_b))


@pytest.mark.network
def test_vs_report_applies_civ_upgrades(live_retriever):
    base = live_retriever.get_vs_report('knight vs halberdier')
    assert base['duel']['winner'] == 'b'
    assert base['a']['applied'] == [] and base['b']['applied'] == []
    upgraded = live_retriever.get_vs_report('paladin franks vs halberdier britons')
    assert 'Blast Furnace' in upgraded['a']['applied']
    assert 'Bloodlines' not in upgraded['a']['applied']      # Franks lack Bloodlines
    assert 'Plate Mail Armor' in upgraded['b']['applied']
    assert upgraded['a']['hp'] == live_retriever.get_unit_info('Paladin')['HP']
    archer = live_retriever.get_vs_report('arbalester britons vs knight')
    assert 'Bracer' in archer['a']['applied'] and archer['a']['attacks'][3] > 6
    for report in (base, upgraded, archer, live_retriever.get_vs_report('monk vs knight')):
        assert _embed_size(vs_embed(report)) <= 6000


@pytest.mark.network
def test_matchup(live_retriever):
    report = live_retriever.get_matchup('britons', 'franks')
    assert any(e['best'] == 'Paladin' for e in report['civ2_edge'])
    assert report['civ1_unique'][0]['name'] == 'Longbowman'
    rng = random.Random(1)
    civs = live_retriever.get_all_civs()
    for _ in range(25):
        c1, c2 = rng.sample(civs, 2)
        assert _embed_size(matchup_embed(live_retriever.get_matchup(c1, c2))) <= 6000, (c1, c2)


@pytest.mark.network
def test_game_plan(live_retriever):
    plan = live_retriever.get_matchup('britons', 'franks')['plan']
    assert plan['opening']['key'] == 'archers'          # Foot Archer civ
    assert plan['opening']['enemy_label'] == 'Scouts'   # Cavalry civ
    assert plan['castle']['core']['name'] == 'Crossbowman'
    assert plan['imperial']['core']['name'] == 'Elite Longbowman'
    # something in the late-game army has to deal with their Paladins
    assert plan['imperial']['support']['family'] in FAMILIES['knights']['beats'] | {'halbs', 'camels', 'monks'}

    franks = live_retriever.get_matchup('franks', 'britons')['plan']
    assert franks['opening']['key'] == 'scouts'
    assert franks['imperial']['core']['name'] == 'Paladin'

    # Mesoamerican civs have no Stable: no Scouts or Knights in their plan
    mayans = live_retriever.get_matchup('mayans', 'aztecs')['plan']
    assert mayans['opening']['key'] != 'scouts'
    assert all(a['family'] not in ('scouts', 'knights') for a in
               (mayans['castle']['core'], mayans['imperial']['core'], mayans['imperial']['support']) if a)


@pytest.mark.network
def test_game_plan_every_civ(live_retriever):
    """Every civ gets a full plan against every other civ, with units it can train."""
    dm = live_retriever.data_manager
    civs = live_retriever.get_all_civs()
    for civ in civs:
        for enemy in civs:
            plan = live_retriever.planner.plan(civ, enemy)
            assert plan['opening']['key'] in OPENINGS, (civ, enemy)
            assert plan['castle']['core'] and plan['imperial']['core'], (civ, enemy)
            for army in (plan['castle']['core'], plan['imperial']['core'], plan['imperial']['support']):
                if army:
                    unit_id = dm._snapshot.indexes['Unit'][army['name'].lower()][1]
                    assert civ in dm.get_unit_availability(unit_id)['available'], (civ, army['name'])


def test_game_plan_tables():
    assert set(OPENING_VS) == set(OPENINGS)
    for (mine, theirs), text in OPENING_WHY.items():
        assert OPENING_VS[mine].get(theirs), (mine, theirs, text)
    known = set(FAMILIES) | {'siege'}
    for family in FAMILIES.values():
        assert family['beats'] <= known
    assert plural('Crossbowman') == 'Crossbowmen'
    assert plural('Knight') == 'Knights'
    assert plural('Elite Skirmisher') == 'Elite Skirmishers'


@pytest.mark.network
def test_quiz_questions_are_valid(live_retriever, tmp_path):
    quiz = Quiz(live_retriever, tmp_path / 'quiz.sqlite3', rng=random.Random(7))
    for category in CATEGORIES:
        keys = quiz.bank.keys(category)
        assert len(keys) > 20, category
        built = [q for q in (quiz.bank.build(k) for k in keys) if q]
        assert len(built) >= 0.9 * len(keys), category
        for question in built:
            assert len(question.options) == 4 and len(set(question.options)) == 4, question.key
            assert 0 <= question.answer < 4 and question.explanation
            assert len(quiz_question_embed(question, category).description) <= 4096


@pytest.mark.network
def test_quiz_matchup_questions(live_retriever, tmp_path):
    bank = Quiz(live_retriever, tmp_path / 'quiz.sqlite3', rng=random.Random(1)).bank
    keys = bank.keys('matchups')
    assert {k.split(':')[0] for k in keys} == {'answer', 'uucounter', 'whocan', 'gap'}
    assert all(bank.build(k) for k in keys)
    franks = bank.build('answer:Franks:4')
    assert 'Paladins' in franks.prompt
    assert franks.options[franks.answer] in {'Halberdiers', 'Heavy Camel Riders', 'Monks', 'Elite Battle Elephants'}
    assert not {'Arbalesters', 'Elite Skirmishers'} & {o for i, o in enumerate(franks.options) if i == franks.answer}
    britons = bank.build('uucounter:Britons')
    assert 'Longbowman' in britons.prompt and britons.options[britons.answer] in {
        'Elite Skirmishers', 'Cavaliers', 'Hussars', 'Elite Eagle Warriors'}
    who = bank.build('whocan:Franks')
    correct = who.options[who.answer]
    assert f"**{correct}**: fully upgraded" in who.explanation
    gap = bank.build('gap:Britons')
    assert gap.options[gap.answer] in {'Bloodlines', 'Parthian Tactics', 'Thumb Ring'}


@pytest.mark.network
def test_quiz_flow(live_retriever, tmp_path):
    quiz = Quiz(live_retriever, tmp_path / 'quiz.sqlite3', rng=random.Random(3))
    token, question = quiz.next_question('me', 'civs', now=1000)
    assert quiz.answer(token, 'A', 'someone else', now=1001).startswith("That's someone else's")
    wrong = next(i for i in range(4) if i != question.answer)
    result = quiz.answer(token, 'ABCD'[wrong], 'me', now=1002)
    assert result['correct'] is False
    assert 'expired' in quiz.answer(token, 'A', 'me', now=1003)
    quiz_result_embed(result)

    # the missed question comes back first once it's due
    token2, again = quiz.next_question('me', 'civs', now=1002 + WRONG_RETRY)
    assert again.key == question.key
    result = quiz.answer(token2, again.answer, 'me', now=1100)
    assert result['correct'] and result['box'] == 1

    stats = quiz.stats('me')
    assert stats['answered'] == 2 and stats['right'] == 1
    quiz_stats_embed(stats, 'me')
