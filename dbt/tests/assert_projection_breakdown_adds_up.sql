-- The routes to points must add up to the projected total for every player and gameweek
-- (blank, single and double gameweeks alike), so the dashboard's chart matches the number shown.
select player_id, gw, n_fixtures, projected_points,
       pts_appearance + pts_goals + pts_assists + pts_clean_sheet + pts_defcon + pts_saves + pts_bonus
         + pts_deductions as sum_of_routes
from {{ ref('mart_player_projection') }}
where abs(pts_appearance + pts_goals + pts_assists + pts_clean_sheet + pts_defcon + pts_saves + pts_bonus
          + pts_deductions - projected_points) > 0.0001
   or (n_fixtures = 0 and (projected_points <> 0 or pts_appearance <> 0))
