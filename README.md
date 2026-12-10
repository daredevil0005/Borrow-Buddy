# BorrowBuddy — Community Item Lending Platform

BorrowBuddy is a web-based community item-lending platform that allows students from different colleges to lend and borrow useful items from one another.

Instead of purchasing an item that may only be needed temporarily, students can discover available items, send borrowing requests, and coordinate the lending and return process through one platform.

The project is developed using **Python, Django, MongoDB Atlas, Bootstrap, HTML, CSS and JavaScript**.

## Features

### Student Features

- Student registration and login.
- Secure password hashing.
- College-based student accounts.
- Browse available items listed by students.
- Search and filter item listings.
- Add new items with descriptions, categories and images.
- Edit and archive personal listings.
- Send borrowing requests with requested dates and messages.
- Track borrowing request status.
- View borrowing history.
- Manage personal listings and borrowing activity.

### Borrowing Workflow

BorrowBuddy supports a structured borrowing lifecycle:

`Pending → Approved / Rejected → Borrowed → Return Requested → Returned`

- Borrowers can request an item.
- Item owners can approve or reject requests.
- Owners can mark an item as handed over.
- Borrowers can request its return.
- Owners can confirm that the item has been returned.

The application enforces ownership and status-transition rules to prevent unauthorized actions.

### Administrator Features

BorrowBuddy includes a dedicated administrator dashboard for centralized platform management.

- Dashboard overview and platform statistics.
- Student management and account suspension/reactivation.
- View and manage item listings across students.
- Inspect borrowing requests and their statuses.
- College management.
- Reports and analytics.
- Activity monitoring.

Administrator functionality is protected through server-side authorization.

## Technology Stack

| Component | Technology |
|---|---|
| Backend | Python, Django |
| Database | MongoDB Atlas |
| Database Driver | PyMongo |
| Frontend | HTML5, CSS3, JavaScript |
| UI Framework | Bootstrap |
| Password Security | Werkzeug |
| Image Handling | Pillow |
| Configuration | python-dotenv |
| Development Environment | Windows, VS Code |

**Database architecture:** BorrowBuddy uses MongoDB through PyMongo for application data. It does not use Django ORM for application records.

## Application Architecture

The application follows a modular Django structure:

- `accounts` — registration, login, student accounts and administration.
- `items` — item creation, browsing, searching and listing management.
- `borrowing` — borrowing requests and their status lifecycle.
- `config` — Django configuration, MongoDB connection and shared utilities.

MongoDB Atlas stores the application's student, college, item and borrowing-request documents.

The application uses custom MongoDB-backed authentication and signed-cookie sessions.

## Project Structure

```text
Borrow-Buddy/
│
├── backend/
│   ├── accounts/
│   │   ├── templates/
│   │   ├── views.py
│   │   ├── admin_views.py
│   │   ├── forms.py
│   │   └── urls.py
│   │
│   ├── items/
│   │   ├── templates/
│   │   ├── views.py
│   │   ├── forms.py
│   │   └── urls.py
│   │
│   ├── borrowing/
│   │   ├── templates/
│   │   ├── views.py
│   │   └── urls.py
│   │
│   ├── config/
│   │   ├── settings.py
│   │   ├── urls.py
│   │   └── database.py
│   │
│   ├── media/
│   ├── static/
│   ├── manage.py
│   ├── requirements.txt
│   ├── .env.example
│   └── README.md
│
└── README.md
```

*The structure above is representative. Refer to the repository for the complete current file structure.*

## Requirements

- Python 3.12 recommended.
- pip.
- MongoDB Atlas account.
- Git.
- VS Code or another Python IDE.

## Installation and Setup

### 1. Clone the repository

```bash
git clone https://github.com/daredevil0005/Borrow-Buddy.git
cd Borrow-Buddy/backend
```

### 2. Create a virtual environment

```bash
python -m venv venv
```

Activate it on Windows PowerShell:

```powershell
.\venv\Scripts\Activate.ps1
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

Create a `.env` file inside the `backend` directory.

```env
SECRET_KEY=your_generated_django_secret_key
DEBUG=True
MONGODB_URI=your_mongodb_atlas_connection_string
MONGODB_DATABASE=borrowbuddy_db
```

Replace the placeholder values with your own configuration.

Never commit `.env` or expose database credentials.

### 5. Configure MongoDB Atlas

1. Create a MongoDB Atlas cluster.
2. Create a database user.
3. Configure Network Access to allow your development machine.
4. Copy the Python connection string.
5. Add the connection string to `MONGODB_URI`.
6. Set the database name in `MONGODB_DATABASE`.

Ensure the database user has the required permissions.

### 6. Run the application checks

```bash
python manage.py check
```

### 7. Start the development server

```bash
python manage.py runserver
```

Open:

`http://127.0.0.1:8000/`

## Administrator Access

BorrowBuddy provides a separate administrator interface.

Admin dashboard:

`http://127.0.0.1:8000/admin/`

Only the designated administrator account should have access to administrative functionality.

Use the existing administrator account configured for the project. Do not publish administrator credentials in this repository.

## Demo Data

For development and demonstration, the project includes a demo-data seeding command:

```bash
python manage.py seed_demo_data
```

This command is intended to create reusable demo students, item listings and borrowing requests.

Run it only after configuring MongoDB and reviewing the command's safety behavior.

Demo credentials, if used, should be shared separately and never used in production.

## Testing

Run the automated test suite:

```bash
python manage.py test
```

Check Django configuration:

```bash
python manage.py check
```

Automated tests using mocked MongoDB collections help verify application logic. Live MongoDB integration should also be tested separately.

## Security Considerations

- Passwords are stored as secure hashes, not plaintext.
- Secret configuration is loaded from environment variables.
- CSRF protection is enabled for state-changing forms.
- Server-side authorization protects restricted pages.
- Students can manage only their own listings and permitted borrowing actions.
- Administrator functionality is restricted to the designated administrator.
- MongoDB connection credentials are not stored in source code.

For production deployment, configure `DEBUG=False`, use a fresh secret key, configure allowed hosts and HTTPS, and review database network access and media-file storage.

## Future Scope

Potential improvements include:

- Email notifications for borrowing requests.
- Better reporting and downloadable analytics.
- College verification.
- Improved moderation and reporting tools.
- Deployment with production-ready media storage.
- Additional usability and accessibility improvements.

## Project Information

**Project Name:** BorrowBuddy  
**Project Type:** MCA Mini Project  
**Category:** Web Application / Community Lending Platform  
**Developer:** Pratik Dabhane  
**GitHub:** [daredevil0005](https://github.com/daredevil0005)

---

BorrowBuddy aims to encourage resource sharing, reduce unnecessary purchases and make useful items more accessible to students across colleges.