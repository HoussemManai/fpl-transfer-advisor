-- Sanity check: no player projects below -2 or above 25 points in one gameweek (even a double).
select player_id, gw, projected_points from {{ ref('mart_player_projection') }}
where projected_points < -2 or projected_points > 25
