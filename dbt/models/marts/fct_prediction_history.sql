{{ config(materialized='incremental', unique_key=['player_id', 'target_gw', 'made_after_gw']) }}
-- Projections saved before each deadline and never thrown away, so accuracy can be measured
-- once the gameweek is played. One row per player, target gameweek and data state (made_after_gw).
-- A rerun before the same deadline replaces that row with the newest projection.
select
    p.player_id,
    p.gw              as target_gw,
    w.last_completed_gw as made_after_gw,
    p.projected_points,
    p.availability,
    now()             as predicted_at
from {{ ref('mart_player_projection') }} p
join {{ ref('stg_gameweek_window') }} w on w.gw = p.gw
