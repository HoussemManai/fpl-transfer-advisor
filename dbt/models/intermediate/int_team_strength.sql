-- Team strength from our own match data (the source's Elo column is empty this season):
-- recency-weighted xG created and xG conceded per match, for every finished gameweek.
with last as (select distinct last_completed_gw from {{ ref('stg_gameweek_window') }}),
player_xg as (
    select
        pm.match_id,
        f.gw,
        coalesce(th.team_code, p.team_code) as team_code,
        pm.xg
    from {{ source('silver', 'player_match') }} pm
    join {{ source('silver', 'fixtures') }} f on f.match_id = pm.match_id
    join {{ source('silver', 'players') }} p on p.player_id = pm.player_id
    left join {{ source('silver', 'team_history') }} th on th.player_id = pm.player_id and th.gw = f.gw
    cross join last l
    where f.finished and f.gw <= l.last_completed_gw
),
team_match as (
    select match_id, gw, team_code, sum(xg) as xg_for
    from player_xg
    group by match_id, gw, team_code
),
with_against as (
    select t.*, o.xg_for as xg_against,
           power(0.5, (l.last_completed_gw - t.gw)::numeric / {{ var('half_life_gws') }}) as w
    from team_match t
    join team_match o on o.match_id = t.match_id and o.team_code <> t.team_code
    cross join last l
)
select
    team_code,
    count(*)                              as matches,
    sum(w * xg_for) / sum(w)              as xg_for_per_match,
    sum(w * xg_against) / sum(w)          as xg_against_per_match
from with_against
group by team_code
