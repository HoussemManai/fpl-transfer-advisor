-- Every team with an upcoming fixture needs a team strength, or its players would silently get no fixture.
with teams_playing as (
    select f.home_team_code as team_code from {{ source('silver', 'fixtures') }} f
    join {{ ref('stg_gameweek_window') }} w on w.gw = f.gw
    union
    select f.away_team_code from {{ source('silver', 'fixtures') }} f
    join {{ ref('stg_gameweek_window') }} w on w.gw = f.gw
)
select t.team_code
from teams_playing t
left join {{ ref('int_team_strength') }} s on s.team_code = t.team_code
where s.team_code is null
