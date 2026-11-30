-- Business rule: a player with availability 0 (e.g. injured, unknown return date) must project 0 points.
select player_id, gw, projected_points from {{ ref('mart_player_projection') }}
where availability = 0 and abs(projected_points) > 0.0001
