-- How good were the projections? One row per player and finished gameweek.
-- ours:   our projection for that gameweek, made with the data up to the gameweek before
--         (made_after_gw = target_gw - 1, the same horizon as FPL's own forecast)
-- fpl:    FPL's own forecast for that gameweek (ep_next of the gameweek before), the baseline to beat
-- actual: the points the player really scored
-- made_before_deadline: false if that projection was saved after the deadline (e.g. the pipeline ran late);
--         those rows are kept for transparency, but the summary only counts the ones made in time
with predictions as (
    select player_id, target_gw, made_after_gw, projected_points, predicted_at
    from {{ ref('fct_prediction_history') }}
    where made_after_gw = target_gw - 1
),
finished as (
    select gw, deadline_time from {{ ref('dim_gameweek') }} where finished
)
select
    p.player_id || '-' || p.target_gw                 as prediction_key,
    p.player_id,
    p.target_gw,
    p.predicted_at,
    p.predicted_at < f.deadline_time                   as made_before_deadline,
    round(p.projected_points::numeric, 2)              as ours,
    prev.ep_next                                       as fpl,
    act.event_points                                   as actual,
    act.minutes                                        as minutes_played,
    round(abs(p.projected_points - act.event_points)::numeric, 2)  as error_ours,
    round(abs(prev.ep_next - act.event_points)::numeric, 2)        as error_fpl
from predictions p
join finished f on f.gw = p.target_gw
join {{ source('silver', 'player_gameweek') }} act
  on act.player_id = p.player_id and act.gw = p.target_gw
left join {{ source('silver', 'player_gameweek') }} prev
  on prev.player_id = p.player_id and prev.gw = p.target_gw - 1
