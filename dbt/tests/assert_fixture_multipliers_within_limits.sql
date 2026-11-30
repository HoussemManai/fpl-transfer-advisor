-- The fixture multipliers must stay inside the configured limits.
select * from {{ ref('int_fixture_difficulty') }}
where attack_mult  not between {{ var('fixture_mult_min') }} and {{ var('fixture_mult_max') }}
   or defence_mult not between {{ var('fixture_mult_min') }} and {{ var('fixture_mult_max') }}
