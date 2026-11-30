-- One row per player: everything the dashboard needs to compare transfer options.
with proj as (
    select
        player_id,
        sum(projected_points) as projected_points_total,
        {% for i in range(1, var('horizon_gws') + 1) %}
        sum(projected_points) filter (where w.horizon_index = {{ i }}) as projected_gw_{{ i }},
        max(p.gw) filter (where w.horizon_index = {{ i }})            as gw_{{ i }},
        {% endfor %}
        sum(pts_goals) as pts_goals, sum(pts_assists) as pts_assists, sum(pts_clean_sheet) as pts_clean_sheet,
        sum(pts_defcon) as pts_defcon, sum(pts_bonus) as pts_bonus, sum(pts_appearance) as pts_appearance,
        sum(pts_saves) as pts_saves, sum(pts_deductions) as pts_deductions
    from {{ ref('mart_player_projection') }} p
    join {{ ref('stg_gameweek_window') }} w on w.gw = p.gw
    group by player_id
),
latest as (
    select distinct on (player_id) player_id, now_cost, cost_change_start, selected_by_percent, status, news
    from {{ ref('fct_player_gameweek') }}
    order by player_id, gw desc
)
select
    d.player_id, d.player_code, d.web_name, d.position, d.team,
    l.now_cost as price,
    l.cost_change_start / 10.0 as price_change_since_start,
    l.selected_by_percent,
    l.status, l.news,
    f.points_last_3, f.minutes_last_3, f.minutes_prev_3,
    case when f.minutes_prev_3 >= 90 and f.minutes_last_3 < f.minutes_prev_3 * 0.5
         then true else false end as losing_minutes,
    pr.projected_points_total,
    {% for i in range(1, var('horizon_gws') + 1) %}pr.gw_{{ i }}, pr.projected_gw_{{ i }},
    {% endfor %}
    pr.pts_appearance, pr.pts_goals, pr.pts_assists, pr.pts_clean_sheet, pr.pts_defcon,
    pr.pts_saves, pr.pts_bonus, pr.pts_deductions,
    round((pr.projected_points_total / nullif(l.now_cost, 0))::numeric, 3) as value_per_million,
    rank() over (partition by d.position order by pr.projected_points_total desc) as rank_in_position
from {{ ref('dim_player') }} d
join latest l on l.player_id = d.player_id
join {{ ref('int_player_form') }} f on f.player_id = d.player_id
join proj pr on pr.player_id = d.player_id
