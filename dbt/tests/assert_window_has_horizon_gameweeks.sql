-- The projection window must contain exactly horizon_gws upcoming gameweeks, numbered 1..N.
select count(*) as n from {{ ref('stg_gameweek_window') }}
having count(*) <> {{ var('horizon_gws') }}
    or max(horizon_index) <> {{ var('horizon_gws') }}
