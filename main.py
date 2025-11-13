from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from services.calculations import calculate

app = FastAPI()

templates = Jinja2Templates(directory="templates")
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.post("/calculate", response_class=HTMLResponse)
async def do_calculate(request: Request):
    # pobieramy dane z formularza (asynchronicznie)
    form = await request.form()

    # UWAGA: calculate() jest funkcją synchroniczną → wywołujemy bez await
    result = calculate(form)

    # przekazujemy słownik 'result' do szablonu
    return templates.TemplateResponse(
        "result.html",
        {
            "request": request,
            "result": result,
        },
    )
