select code as team_code, id as team_id, name, short_name, elo, strength
from {{ source('silver', 'teams') }}
