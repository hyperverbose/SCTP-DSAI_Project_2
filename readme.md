# London Bikes Analysis

### Requirements 

1. Set up GCS Application Default Credentials
    ```
    gcloud auth application-default login
    ```  
       
2. A Google Cloud project with the BigQuery API enabled; input your project ID in .env and dbt_bikes/profile.yml.

3. Two environment files are provided:
    - env_dbt(bike) is for dbt modelling and notebooks
    - env_st(bike2) for running the dashboard (app.py)

### Repository Contents





# London Bikes Dashboard

### Requirements 

1. Set up GCS Application Default Credentials
    ```
    gcloud auth application-default login
    ```  
       
2. A Google Cloud project with the BigQuery API enabled; input your project ID in .env and dbt_bikes/profile.yml.

3. Use the `bike` Conda environment for dbt and notebooks. For the dashboard on macOS, use the project `.venv` as shown below.

### Run the Streamlit Dashboard

From the project directory, create the dashboard environment once and install its dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install streamlit altair pydeck plotly google-cloud-bigquery pandas pyarrow db-dtypes
```

Whenever you open a new terminal, activate `.venv` from the project directory before running the app:

```bash
source .venv/bin/activate
python -m streamlit run app.py
```

### Run the dashboard on Linux

The setup commands above also work on Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install streamlit altair pydeck plotly google-cloud-bigquery pandas pyarrow db-dtypes
python -m streamlit run app.py
```

### Run the dashboard on Windows (PowerShell)

From the project directory, create and activate the virtual environment, install the dashboard dependencies, and start the app:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install streamlit altair pydeck plotly google-cloud-bigquery pandas pyarrow db-dtypes
python -m streamlit run app.py
```

If PowerShell blocks environment activation, allow scripts for the current terminal session and activate again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

