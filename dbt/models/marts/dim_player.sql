-- player_code is the stable key across seasons; player_id is this season's id.
select
    p.player_id,
    p.player_code,
    p.web_name,
    p.first_name || ' ' || p.second_name as full_name,
    p.position,
    p.team_code,
    t.short_name as team
from {{ source('silver', 'players') }} p
left join {{ source('silver', 'teams') }} t on t.code = p.team_code
