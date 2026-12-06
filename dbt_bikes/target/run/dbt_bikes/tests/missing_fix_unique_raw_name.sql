
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  with normalised_mappings as (
    select
        nullif(
            regexp_replace(regexp_replace(trim(raw_name), r'\s+', ' '), r'\s+,', ','),
            ''
        ) as raw_name,
        nullif(
            regexp_replace(regexp_replace(trim(correct_name), r'\s+', ' '), r'\s+,', ','),
            ''
        ) as correct_name
    from `project-e798464b-cd8b-491d-95d`.`dbt_bikes`.`missing_fix`
)

select
    raw_name,
    count(*) as mapping_rows
from normalised_mappings
where raw_name is not null
  and correct_name is not null
group by raw_name
having count(*) > 1
  
  
      
    ) dbt_internal_test