-- One row per team per upcoming fixture, with multipliers from the opponent's strength.
--   attack_mult  = opponent's xG conceded / league average  (>1: leaky opponent, more goals for us)
--   defence_mult = opponent's xG created  / league average  (>1: dangerous opponent, fewer clean sheets)
-- Home teams get the home factor. Double gameweeks give two rows, blank gameweeks none.
with fx as (
    select gw, match_id, home_team_code as team_code, away_team_code as opponent_code, true as is_home
    from {{ source('silver', 'fixtures') }}
    union all
    select gw, match_id, away_team_code, home_team_code, false
    from {{ source('silver', 'fixtures') }}
),
league as (
    select avg(xg_for_per_match) as avg_xg from {{ ref('int_team_strength') }}
)
select
    fx.gw, fx.match_id, fx.team_code, fx.opponent_code, fx.is_home,
    o.xg_for_per_match     as opponent_xg_for,
    o.xg_against_per_match as opponent_xg_against,
    greatest({{ var('fixture_mult_min') }}, least({{ var('fixture_mult_max') }},
        o.xg_against_per_match / l.avg_xg
        * case when fx.is_home then {{ var('home_factor') }} else 1 / {{ var('home_factor') }} end)) as attack_mult,
    greatest({{ var('fixture_mult_min') }}, least({{ var('fixture_mult_max') }},
        o.xg_for_per_match / l.avg_xg
        * case when fx.is_home then 1 / {{ var('home_factor') }} else {{ var('home_factor') }} end)) as defence_mult
from fx
join {{ ref('stg_gameweek_window') }} w on w.gw = fx.gw
join {{ ref('int_team_strength') }} o on o.team_code = fx.opponent_code
cross join league l
