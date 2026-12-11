# Entity-Relationship Diagram

LibraryHub organizes its database across four primary domain apps (`accounts`, `catalog`, `circulation`, and `analytics`) backed by SQLite in development/single-node deployments.

```mermaid
erDiagram
    USER ||--o{ READING_GOAL : sets
    USER ||--o{ ISSUE : borrows
    USER ||--o{ RESERVATION : places
    USER ||--o{ NOTIFICATION : receives
    USER ||--o{ WISHLIST : saves
    USER ||--o{ BOOK_REVIEW : writes
    USER ||--o{ BOOK_REQUEST : submits
    USER ||--o{ BOOK_DONATION : donates
    USER ||--o{ BOOK_NOTE : leaves
    USER ||--o{ BOOK_QUESTION_LOG : asks
    USER ||--o{ ROOM_BOOKING : reserves
    USER ||--o{ BLIND_DATE_PICK : draws
    USER ||--o{ TIME_CAPSULE : writes
    USER ||--o{ AUDIT_LOG : triggers
    USER ||--o{ COMMUNITY_GOAL : updates

    CATEGORY ||--o{ BOOK : classifies
    CATEGORY ||--o{ BLIND_DATE_PICK : themes

    BOOK ||--o{ ISSUE : tracked_in
    BOOK ||--o{ RESERVATION : queued_for
    BOOK ||--o{ WISHLIST : wishlisted_in
    BOOK ||--o{ BOOK_REVIEW : reviewed_in
    BOOK ||--o{ BOOK_NOTE : annotated_with
    BOOK ||--o| BOOK_INSIGHT : cached_summary
    BOOK ||--o{ BOOK_QUESTION_LOG : questioned_about
    BOOK ||--o{ BLIND_DATE_PICK : selected_as
    BOOK ||--o{ TIME_CAPSULE : inspires
    BOOK ||--o{ BOOK_DONATION : added_from

    ISSUE ||--o| BLIND_DATE_PICK : fulfills
    ROOM ||--o{ ROOM_BOOKING : scheduled_for

    USER {
        int id PK
        string username UK
        string email
        string role
        string phone
        string member_code UK
        bool is_active_member
        string membership_plan
        date membership_expires_at
        bool is_2fa_enabled
        int reward_points
        bool reading_twin_opt_in
        string reading_twin_nickname
    }

    READING_GOAL {
        int id PK
        int member_id FK
        int year
        int target_books
        datetime updated_at
    }

    CATEGORY {
        int id PK
        string name UK
    }

    BOOK {
        int id PK
        string title
        string author
        string isbn UK
        int category_id FK
        string publisher
        int publication_year
        int pages
        string language
        string cover_url
        string shelf_location
        int total_copies
        int available_copies
        datetime created_at
    }

    BOOK_REVIEW {
        int id PK
        int book_id FK
        int member_id FK
        int rating
        text comment
        datetime created_at
    }

    BOOK_REQUEST {
        int id PK
        int member_id FK
        string title
        string author
        string status
        text admin_note
        datetime created_at
    }

    BOOK_DONATION {
        int id PK
        int member_id FK
        string title
        string author
        string isbn
        string condition
        string status
        int points_awarded
        int catalog_book_id FK
        int reviewed_by_id FK
    }

    BOOK_NOTE {
        int id PK
        int book_id FK
        int author_id FK
        string text
        bool is_hidden
        datetime created_at
    }

    BOOK_INSIGHT {
        int id PK
        int book_id FK
        text short_summary
        text who_is_this_for
        json discussion_questions
        string model_name
    }

    BOOK_QUESTION_LOG {
        int id PK
        int book_id FK
        int member_id FK
        date asked_on
        datetime created_at
    }

    ISSUE {
        int id PK
        int book_id FK
        int member_id FK
        date issue_date
        date due_date
        date return_date
        decimal fine_amount
        bool fine_paid
        bool fine_waived
        bool renewed
        string condition_status
        decimal replacement_cost
    }

    RESERVATION {
        int id PK
        int book_id FK
        int member_id FK
        datetime reserved_on
        string status
        datetime notified_at
        datetime expires_at
    }

    NOTIFICATION {
        int id PK
        int member_id FK
        string message
        string link
        bool is_read
        datetime created_at
    }

    WISHLIST {
        int id PK
        int book_id FK
        int member_id FK
        datetime created_at
    }

    ROOM {
        int id PK
        string name UK
        int capacity
        string location
        string amenities
        bool is_active
    }

    ROOM_BOOKING {
        int id PK
        int room_id FK
        int member_id FK
        date date
        time start_time
        time end_time
        string status
    }

    BLIND_DATE_PICK {
        int id PK
        int member_id FK
        int book_id FK
        int genre_id FK
        string mood
        string hint_words
        string page_range
        string status
        bool is_revealed
        int issue_id FK
        int surprise_rating
    }

    TIME_CAPSULE {
        int id PK
        int member_id FK
        int book_id FK
        text message
        date deliver_on
        bool delivered
        datetime delivered_at
    }

    AUDIT_LOG {
        int id PK
        int user_id FK
        string action
        string target
        text details
        datetime timestamp
    }

    COMMUNITY_GOAL {
        int id PK
        int year
        int month
        int target_books
        int updated_by_id FK
    }
```

## Key Data Integrity Rules

- **Stock consistency**: `Issue` mutations run inside `transaction.atomic()` with `select_for_update()` row locking on both `Book` and `User` (`circulation/services.py`), ensuring `available_copies` never drops below `0` or exceeds `total_copies`.
- **Protect active history**: `Issue.book` and `Issue.member` use `on_delete=models.PROTECT`, preventing deletion of books or users that carry historical loans.
- **Role-scoped uniqueness**: `Wishlist(book, member)`, `BookReview(book, member)`, `ReadingGoal(member, year)`, and `CommunityGoal(year, month)` enforce database-level uniqueness constraints.
- **Hot-path indexes**: Composite and single-column indexes exist on `Book.isbn`, `Issue(member)`, `Issue(book)`, `Issue(return_date)`, `Issue(member, return_date)`, `Reservation(status)`, and `Reservation(book, status)`.
