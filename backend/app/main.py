from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from backend.app.api.reports import router as reports_router

app = FastAPI(title='Azure FinOps Agent', version='1.0.0')

app.add_middleware(
    CORSMiddleware,
    allow_origins=['*'],
    allow_credentials=True,
    allow_methods=['*'],
    allow_headers=['*'],
)


@app.get('/health')
def health():
    return {'status': 'ok'}


app.include_router(reports_router)
