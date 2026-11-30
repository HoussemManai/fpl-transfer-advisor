-- Business rule: availability is a probability.
select * from {{ ref('int_player_availability') }}
where availability < 0 or availability > 1
