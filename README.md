# College Management System

A web app for managing college departments and students, with an AI assistant that can answer questions about college data and uploaded documents.

## Features

- Sign up and sign in with a personal account.
- View an overview of students and departments.
- Add and search students, and manage departments.
- Upload supported documents and ask the assistant questions about them.
- Use the Gemini-powered assistant to ask questions or request college data updates.

## Screenshots

| Sign in | Create account |
|:--:|:--:|
| ![Sign-in page](screenshots/sign-in.png) | ![Create-account page](screenshots/sign-up.png) |

| Overview | Students |
|:--:|:--:|
| ![Overview page](screenshots/overview.png) | ![Students page](screenshots/students.png) |

| Departments | Documents |
|:--:|:--:|
| ![Departments page](screenshots/departments.png) | ![Documents page](screenshots/documents.png) |

### AI assistant

![AI assistant panel](screenshots/assistant.png)

## Run locally

Requires Python 3.10 or later.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Add your Gemini API key to `.env`:

```env
GEMINI_API_KEY=your_api_key
```

Start the application:

```bash
uvicorn main:app --reload
```

Open [http://localhost:8000](http://localhost:8000). Interactive API documentation is available at [http://localhost:8000/docs](http://localhost:8000/docs).

The app creates a local SQLite database (`college.db`) and an `uploads/` directory as needed. Keep `.env` private; local data and uploaded files are excluded from Git.
