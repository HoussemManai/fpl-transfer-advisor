-- Projected points per player per upcoming gameweek, split into routes to points.
-- per fixture:  per-90 points (FPL scoring rules, adjusted for the opponent) x expected minutes / 90
-- per gameweek: sum over the club's fixtures (0 in a blank, 2 in a double gameweek) x availability
with base as (
    select
        p.player_id, p.web_name, p.position, p.team_code, p.team,
        a.gw, a.availability,
        f.expected_minutes, f.xg_per90, f.xa_per90, f.xgc_per90, f.saves_per90, f.bonus_per90,
        f.yellow_per90, f.red_per90, f.defcon_hit_rate,
        r.appearance_pts, r.goal_pts, r.assist_pts, r.clean_sheet_pts, r.defcon_pts,
        r.conceded_penalty_per_goal, r.points_per_save
    from {{ ref('dim_player') }} p
    join {{ ref('int_player_form') }} f on f.player_id = p.player_id
    join {{ ref('int_player_availability') }} a on a.player_id = p.player_id
    join {{ ref('scoring_rules') }} r on r.position = p.position
),
per_fixture as (
    select
        b.*,
        fx.match_id,
        fx.attack_mult,
        fx.defence_mult,
        b.expected_minutes / 90.0 as minutes_share,
        -- routes to points, per 90 minutes, for this fixture
        b.appearance_pts                                                as r_appearance,
        b.goal_pts   * b.xg_per90 * fx.attack_mult                      as r_goals,
        b.assist_pts * b.xa_per90 * fx.attack_mult                      as r_assists,
        b.clean_sheet_pts * exp(-b.xgc_per90 * fx.defence_mult)         as r_clean_sheet,
        b.defcon_pts * b.defcon_hit_rate                                as r_defcon,
        b.points_per_save * b.saves_per90                               as r_saves,
        b.bonus_per90                                                   as r_bonus,
        -(b.yellow_per90 + 3 * b.red_per90)
          - b.conceded_penalty_per_goal * b.xgc_per90 * fx.defence_mult as r_deductions
    from base b
    left join {{ ref('int_fixture_difficulty') }} fx on fx.team_code = b.team_code and fx.gw = b.gw
)
select
    player_id, web_name, position, team_code, team, gw,
    count(match_id)                as n_fixtures,
    max(availability)              as availability,
    max(expected_minutes)          as expected_minutes,
    -- each route = per-90 value x minutes share x availability, summed over the gameweek's fixtures
    -- only real fixtures count: in a blank gameweek (no match_id) every route and the total are 0
    {% for r in ['appearance', 'goals', 'assists', 'clean_sheet', 'defcon', 'saves', 'bonus', 'deductions'] %}
    coalesce(sum(r_{{ r }} * minutes_share * availability) filter (where match_id is not null), 0) as pts_{{ r }},
    {% endfor %}
    coalesce(sum((r_appearance + r_goals + r_assists + r_clean_sheet + r_defcon + r_saves + r_bonus + r_deductions)
                 * minutes_share * availability) filter (where match_id is not null), 0) as projected_points,
    -- the same without the fixture adjustment, to check against the Week 1 reference script
    max((b_appearance + b_goals + b_assists + b_clean + b_defcon + b_saves + b_bonus + b_deduct) * minutes_share)
        as points_per_match_no_fixture_adj
from (
    select pf.*,
        r_appearance as b_appearance,
        goal_pts * xg_per90 as b_goals, assist_pts * xa_per90 as b_assists,
        clean_sheet_pts * exp(-xgc_per90) as b_clean, r_defcon as b_defcon, r_saves as b_saves, r_bonus as b_bonus,
        -(yellow_per90 + 3 * red_per90) - conceded_penalty_per_goal * xgc_per90 as b_deduct
    from per_fixture pf
) x
group by player_id, web_name, position, team_code, team, gw
