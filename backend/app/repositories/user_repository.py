"""User repository — email lookup and identity queries."""

from sqlalchemy import select

from app.models.user import User
from app.repositories.base import BaseRepository


class UserRepository(BaseRepository[User]):
    """User lookups by email, case-insensitively."""

    model = User

    def get_by_email(self, email: str) -> User | None:
        """Fetch a user by email (lowercased for comparison), or None if none matches."""
        stmt = select(User).where(User.email == email.lower())
        return self.db.execute(stmt).scalar_one_or_none()

    def email_exists(self, email: str) -> bool:
        """Whether a user with this email already exists."""
        return self.get_by_email(email) is not None
