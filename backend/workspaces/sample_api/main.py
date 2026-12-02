from fastapi import FastAPI

app = FastAPI(title="Sample Task API")

tasks = []


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/tasks")
def list_tasks():
    return tasks


@app.post("/tasks")
def create_task(title: str):
    task = {"id": len(tasks) + 1, "title": title, "done": False}
    tasks.append(task)
    return task
