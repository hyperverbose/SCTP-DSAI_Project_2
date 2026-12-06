
    
    

with dbt_test__target as (

  select rental_id as unique_field
  from `project-3abb2516-714a-48f9-8a7`.`dbt_bikes`.`fact_hires`
  where rental_id is not null

)

select
    unique_field,
    count(*) as n_records

from dbt_test__target
group by unique_field
having count(*) > 1


