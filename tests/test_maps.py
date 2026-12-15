"""?map: map profiles, civ picks, the ranked pool and community win rates."""
from datetime import datetime, timedelta, timezone

import pytest

from bot.learn_formatting import map_civ_embed, map_embed, map_pool_embed
from manager.maps import (MAP_PROFILES, MapPicker, MapSources, classify_description, fit_verdict, map_key)

NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)


def _embed_size(embed):
    data = embed.to_dict()
    total = len(data.get('title', '')) + len(data.get('description', ''))
    total += len(data.get('footer', {}).get('text', ''))
    for field in data.get('fields', []):
        assert len(field['name']) <= 256 and len(field['value']) <= 1024, field['name']
        total += len(field['name']) + len(field['value'])
    return total


# ---------------- offline ----------------

def test_map_key():
    assert map_key('Black Forest') == map_key('black_forest') == map_key('rm_black-forest') == 'blackforest'
    assert map_key('MegaRandom') == 'megarandom'


def test_profiles_and_description_guess():
    arena = MapPicker.profile_for('arena')
    assert arena['name'] == 'Arena' and arena['style'] == 'closed' and not arena['guessed']
    assert MapPicker.profile_for('Islands')['water'] == 2
    guessed = MapPicker.profile_for('Frigid Lake', 'Their towns are left exposed to enemy raids.')
    assert guessed['guessed'] and guessed['style'] == 'open'
    assert classify_description('Each player starts alone on an island')[1] == 2
    assert classify_description('A palisade wall around your base') == ('closed', 0)
    assert classify_description('Four lakes full of fish') == ('hybrid', 1)
    assert all(style in ('open', 'hybrid', 'closed') and water in (0, 1, 2)
               for style, water, _ in MAP_PROFILES.values())


def _stats_file(generated):
    return {'meta': {'generated': generated.isoformat(), 'patchLabel': 'Update 1'},
            'mapCiv': {'1v1': {'arabia': {'franks': [1000, 550], 'britons': [800, 360],
                                          'tiny': [10, 9]},
                               'scandanavia': {'vikings': [200, 120]}}}}


def test_win_rates_fresh_stale_and_aliases():
    max_age = timedelta(days=30)
    fresh = MapSources.parse_win_rates(_stats_file(NOW - timedelta(days=3)), 'Arabia', '1v1', max_age, NOW)
    assert not fresh['stale'] and fresh['civs']['franks'] == (1000, 0.55)
    stale = MapSources.parse_win_rates(_stats_file(NOW - timedelta(days=60)), 'Arabia', '1v1', max_age, NOW)
    assert stale['stale']
    assert MapSources.parse_win_rates(_stats_file(NOW), 'Scandinavia', '1v1', max_age, NOW)['civs']['vikings']
    assert MapSources.parse_win_rates(_stats_file(NOW), 'Arena', '1v1', max_age, NOW) is None
    assert MapSources.parse_win_rates(_stats_file(NOW), 'Arabia', 'team', max_age, NOW) is None
    # 'tiny' has too few games to count
    assert [civ for civ, _, _ in MapSources.best_win_rates(fresh)] == ['franks', 'britons']


class _Response:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class _FakeCompanion:
    headers = {}

    def get(self, url, params=None, timeout=None):
        if '/leaderboards/' in url:
            return _Response({'players': [{'profileId': params['page'] * 100 + i} for i in range(25)]})
        recent = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')
        request = f"{params['profile_ids'][:5]}-{params['page']}"
        matches = [{'matchId': f'{request}-{i}', 'started': recent,
                    'mapName': 'Arabia' if i % 2 else 'Arena'} for i in range(4)]
        matches += [
            {'matchId': f'{request}-old', 'started': '2020-01-01T00:00:00.000Z', 'mapName': 'Islands'},
            {'matchId': 'same-game', 'started': recent, 'mapName': 'Michi'},   # in every response
        ]
        if request == '2000-1':
            matches.append({'matchId': 'once', 'started': recent, 'mapName': 'Cliffbound'})
        return _Response({'matches': matches})


def test_ranked_pool_counts_recent_games():
    pool = dict(MapSources(session=_FakeCompanion()).ranked_pool('1v1'))
    assert pool['Arabia'] == pool['Arena'] == 18
    assert 'Islands' not in pool        # too old
    assert 'Michi' not in pool          # the same game seen several times counts once
    assert 'Cliffbound' not in pool     # a single game is noise


def test_map_embeds_offline():
    profile = MapPicker.profile_for('Arabia')
    picks = {'picks': [{'civ': 'Franks', 'score': 1, 'reasons': ['Scouts → Knights']},
                       {'civ': 'Britons', 'score': 0.5, 'reasons': ['Archers → Crossbowmen']}]}
    fresh = MapSources.parse_win_rates(_stats_file(NOW), 'Arabia', '1v1', timedelta(days=30), NOW)
    embed = map_embed(profile, picks, '1v1', fresh, civ_names=['Franks', 'Britons'])
    assert '55.0%' in embed.fields[0].value and embed.fields[1].name.startswith('📊')
    stale = dict(fresh, stale=True)
    hidden = map_embed(profile, picks, '1v1', stale)
    assert '%' not in hidden.fields[0].value and len(hidden.fields) == 1
    assert 'hidden' in hidden.footer.text

    pool = map_pool_embed({'1v1': [('Arabia', 30), ('Arena', 10)], 'team': None}, MapPicker.profile_for)
    assert 'Arabia' in pool.fields[0].value and 'Closed' in pool.fields[0].value
    assert 'Couldn' in map_pool_embed({}, MapPicker.profile_for).description


def test_civ_win_rate_and_verdict():
    fresh = MapSources.parse_win_rates(_stats_file(NOW), 'Arabia', '1v1', timedelta(days=30), NOW)
    assert MapSources.civ_win_rate(fresh, 'Franks') == {'games': 1000, 'rate': 0.55, 'rank': 1, 'of': 2}
    assert MapSources.civ_win_rate(fresh, 'Tiny')['rank'] is None        # too few games to rank
    assert MapSources.civ_win_rate(fresh, 'Aztecs') is None
    assert [fit_verdict(r, 50) for r in (1, 10, 30, 45)] == ['Great pick', 'Good pick', 'Average pick',
                                                              'Weak pick']


def test_map_civ_embed_offline():
    profile = MapPicker.profile_for('Arabia')
    fit = {'civ': 'Franks', 'roles': [(None, 3, 50)],
           'components': [{'label': 'Early aggression', 'rank': 2, 'of': 50, 'note': 'Scouts → Knights',
                           'weight': 1.0},
                          {'label': 'Late game', 'rank': 45, 'of': 50, 'note': '', 'weight': 0.15}]}
    fresh = MapSources.parse_win_rates(_stats_file(NOW), 'Arabia', '1v1', timedelta(days=30), NOW)
    embed = map_civ_embed(profile, fit, '1v1', fresh)
    assert embed.title == '🗺️ Franks on Arabia (1v1)' and 'Great pick' in embed.description
    assert '✅ **Early aggression**: #2  ·  Scouts → Knights' in embed.fields[0].value
    assert '⚠️ **Late game**: #45' in embed.fields[0].value
    assert '55.0%' in embed.fields[1].value and '#1 of 2' in embed.fields[1].value
    team = map_civ_embed(profile, dict(fit, roles=[('pocket', 30, 50), ('flank', 4, 50)]), 'team', None)
    assert 'Great pick** as a team civ' in team.description and '🏹 Flank: #4 of 50' in team.description
    assert len(team.fields) == 1 and 'No win-rate data' in team.footer.text


# ---------------- live data ----------------

@pytest.mark.network
def test_picks_for_every_map(live_retriever):
    picker = live_retriever.map_picker
    civs = set(live_retriever.get_all_civs())
    for name in MAP_PROFILES:
        profile = picker.profile_for(name)
        for ladder in ('1v1', 'team'):
            result = picker.picks(profile, ladder)
            lists = [result['picks']] if 'picks' in result else [result['pocket'], result['flank']]
            for picks in lists:
                assert picks and all(p['civ'] in civs and p['reasons'] for p in picks), (name, ladder)
            assert _embed_size(map_embed(profile, result, ladder, None)) <= 6000


@pytest.mark.network
def test_picks_follow_the_map_type(live_retriever):
    picker = live_retriever.map_picker
    dm = live_retriever.data_manager

    def top(name, ladder='1v1'):
        return [p['civ'] for p in picker.picks(picker.profile_for(name), ladder)['picks']]

    naval = [c for c in top('Islands') if 'naval' in dm.get_civ_parsed_info(c)['civ_type'].lower()]
    assert len(naval) >= 4
    assert top('Arabia') != top('Arena')
    assert set(picker.picks(picker.profile_for('Arabia'), 'team')) == {'pocket', 'flank'}
    # water maps don't split into pocket and flank
    assert 'picks' in picker.picks(picker.profile_for('Islands'), 'team')


@pytest.mark.network
def test_civ_fit(live_retriever):
    picker = live_retriever.map_picker
    split = live_retriever.split_map_and_civ
    assert split('arabia franks') == split('franks arabia') == ('Arabia', 'Franks')
    assert split('black forest brits') == ('Black Forest', 'Britons')
    for name in MAP_PROFILES:          # no map name is read as a map plus a civ
        assert split(name) == (name, None), name

    civs = live_retriever.get_all_civs()
    for name in ('Arabia', 'Arena', 'Islands', 'Black Forest'):
        profile = picker.profile_for(name)
        for ladder in ('1v1', 'team'):
            top = picker.picks(profile, ladder)
            fits = {civ: picker.civ_fit(profile, civ, ladder) for civ in civs}
            for fit in fits.values():
                assert fit['components'] and all(1 <= rank <= of == len(civs) for _, rank, of in fit['roles'])
                assert _embed_size(map_civ_embed(profile, fit, ladder, None)) <= 6000
            # the best picks rank at the top
            if 'picks' in top and not (profile['water'] < 2 and profile['style'] != 'closed'):
                assert fits[top['picks'][0]['civ']]['roles'][0][1] == 1
            if 'pocket' in top:
                assert dict((r, k) for r, k, _ in fits[top['pocket'][0]['civ']]['roles'])['pocket'] == 1
    assert picker.civ_fit(picker.profile_for('Arabia'), 'Not a civ') is None

    plan = live_retriever.planner.map_plan('Franks', picker.profile_for('Arabia'))
    assert plan['opening'] == 'Scouts' and plan['imperial'] and not plan['navy']
    islands = live_retriever.planner.map_plan('Vikings', picker.profile_for('Islands'))
    assert 'Galleys' in islands['opening'] and 'Galleon' in islands['navy']
    embed = map_civ_embed(picker.profile_for('Arabia'), picker.civ_fit(picker.profile_for('Arabia'), 'Franks'),
                          '1v1', None, plan=plan)
    assert embed.fields[-1].name == '📋 Game plan on this map' and embed.fields[-1].value.startswith('**Scouts →')

    suggest = live_retriever.suggest_map_query
    assert suggest('arabia ')[0] == 'arabia team' and 'arabia Franks' in suggest('arabia fr')
    assert suggest('black forest team az') == ['black forest team Aztecs']
    assert suggest('ara')[0] == 'Arabia'


@pytest.mark.network
def test_matchup_on_a_map(live_retriever):
    from bot.learn_formatting import matchup_embed
    picker, planner = live_retriever.map_picker, live_retriever.planner
    civs = live_retriever.get_all_civs()
    arena, arabia, islands = (picker.profile_for(m) for m in ('Arena', 'Arabia', 'Islands'))

    def openings(profile):
        return [planner.plan(a, b, profile)['opening']['key'] for a in civs[:15] for b in civs[15:30]]

    # closed maps make a Fast Castle much more common, open maps never pick it
    assert openings(arena).count('fast_castle') > 3 * max(1, openings(None).count('fast_castle'))
    assert 'fast_castle' not in openings(arabia)
    assert set(openings(islands)) == {'navy'}
    assert planner.plan('Franks', 'Britons')['map'] is None

    report = live_retriever.get_matchup('Franks', 'Britons', islands)
    on_map = {'profile': islands, 'stats': None,
              'rows': [(c, picker.civ_fit(islands, c), None) for c in ('Franks', 'Britons')]}
    embed = matchup_embed(report, '?', on_map)
    assert embed.title == 'Franks  vs  Britons on Islands: game plan' and 'Water map' in embed.description
    assert embed.fields[0].name == '🗺️ On Islands' and '**Britons:** #' in embed.fields[0].value
    assert 'Your navy' in embed.fields[1].value
    assert _embed_size(embed) <= 6000
