# London Bikes Analysis

## 1. London Bikes Dashboard

This browser-based dashboard analyses London Bikes' bicycle hires, providing metrics related to station over/under-utilisation, missing bicycles, hiring frequency and hiring timing. GCS-hosted data is fed into a dbt-Bigquery pipeline and Streamlit/Plotly dashboard.   

### Requirements 

1. Set up GCS Application Default Credentials
    ```
    gcloud auth application-default login
    ```  
       
2. A Google Cloud project with the BigQuery API enabled; input your project ID in .env and dbt_bikes/profile.yml.

3. Use the `bike` Conda environment for dbt and notebooks. For the dashboard, use the project `.venv` as shown below.

#### Run the Streamlit Dashboard macOS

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

#### Run the dashboard on Linux

The setup commands above also work on Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install streamlit altair pydeck plotly google-cloud-bigquery pandas pyarrow db-dtypes
python -m streamlit run app.py
```

#### Run the dashboard on Windows (PowerShell)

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

### Features

