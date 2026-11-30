-- Availability per player per upcoming gameweek (0 to 1), from FPL status and injury news.
-- FPL's chance_of_playing covers only the NEXT round, so the news text is turned into a return date:
--   "Expected back 20 Dec" / "Suspended until 2 Dec" -> available from that date on
--   injured/suspended/unavailable with no date       -> unavailable for the whole horizon
with latest as (
    select distinct on (player_id) player_id, gw, status, news, chance_of_playing_next_round
    from {{ ref('fct_player_gameweek') }}
    order by player_id, gw desc                      -- the most recent snapshot of each player
),
ref_deadline as (
    select deadline_time from {{ source('silver', 'gameweeks') }}
    where gw = (select distinct last_completed_gw from {{ ref('stg_gameweek_window') }})
),
parsed as (
    select
        l.*,
        regexp_match(l.news, '(?:Expected back|until)\s+(\d{1,2})\s+([A-Z][a-z]{2})') as m,
        r.deadline_time as ref_time
    from latest l cross join ref_deadline r
),
dated as (
    select
        p.*,
        case when m is not null then
            -- the news has no year: pick the next occurrence after the reference deadline
            case when to_date(m[1] || ' ' || m[2] || ' ' || extract(year from ref_time)::int, 'DD Mon YYYY')
                      >= (ref_time - interval '60 days')::date
                 then to_date(m[1] || ' ' || m[2] || ' ' || extract(year from ref_time)::int, 'DD Mon YYYY')
                 else to_date(m[1] || ' ' || m[2] || ' ' || (extract(year from ref_time)::int + 1), 'DD Mon YYYY')
            end
        end as expected_return_date
    from parsed p
)
select
    d.player_id,
    w.gw,
    d.status,
    d.news,
    d.expected_return_date,
    case
        when d.status = 'a' then 1.0
        when d.expected_return_date is not null
            then case when d.expected_return_date <= w.deadline_time::date then 1.0 else 0.0 end
        when d.status = 'd' and d.chance_of_playing_next_round is not null
            then case when w.horizon_index = 1 then d.chance_of_playing_next_round / 100.0 else 1.0 end
        else 0.0
    end as availability
from dated d
cross join {{ ref('stg_gameweek_window') }} w
