select gw, deadline_time, finished, data_checked, is_current, is_next
from {{ source('silver', 'gameweeks') }}
