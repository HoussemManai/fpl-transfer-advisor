-- One row per player per gameweek, with the club he played for in that gameweek.
select
    pg.*,
    p.position,
    coalesce(th.team_code, p.team_code) as team_code
from {{ source('silver', 'player_gameweek') }} pg
join {{ source('silver', 'players') }} p on p.player_id = pg.player_id
left join {{ source('silver', 'team_history') }} th on th.player_id = pg.player_id and th.gw = pg.gw
