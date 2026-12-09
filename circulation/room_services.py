from datetime import date, datetime, time, timedelta

from django.db import transaction
from django.utils import timezone

from accounts.models import User
from circulation.models import Room, RoomBooking


class RoomBookingError(Exception):
    """Domain error raised for invalid study room booking operations."""


@transaction.atomic
def create_room_booking(
    room_id: int,
    member: User,
    booking_date: date,
    start_time: time,
    end_time: time,
    purpose: str = '',
) -> RoomBooking:
    """Validate and book a study room slot atomically, enforcing no overlaps and max 2 hours."""
    room = Room.objects.select_for_update().filter(pk=room_id).first()
    if room is None:
        raise RoomBookingError('Selected study room was not found.')
    if not room.is_active:
        raise RoomBookingError(f'{room.name} is currently unavailable for booking.')
    if booking_date < timezone.localdate():
        raise RoomBookingError('Cannot book a study room for a past date.')
    if end_time <= start_time:
        raise RoomBookingError('End time must be after start time.')

    duration = datetime.combine(booking_date, end_time) - datetime.combine(
        booking_date, start_time
    )
    if duration > RoomBooking.MAX_DURATION:
        raise RoomBookingError('Maximum duration is 2 hours per booking.')

    has_conflict = (
        RoomBooking.objects.select_for_update()
        .filter(
            room=room,
            date=booking_date,
            status=RoomBooking.Status.CONFIRMED,
            start_time__lt=end_time,
            end_time__gt=start_time,
        )
        .exists()
    )
    if has_conflict:
        raise RoomBookingError(
            f'{room.name} is already booked on {booking_date:%b %d} during that time window.'
        )

    return RoomBooking.objects.create(
        room=room,
        member=member,
        date=booking_date,
        start_time=start_time,
        end_time=end_time,
        purpose=purpose.strip(),
        status=RoomBooking.Status.CONFIRMED,
    )


@transaction.atomic
def cancel_room_booking(booking_id: int, acting_user: User) -> RoomBooking:
    """Cancel a confirmed study room booking if owned by the caller or an admin."""
    booking = (
        RoomBooking.objects.select_for_update()
        .select_related('room', 'member')
        .filter(pk=booking_id)
        .first()
    )
    if booking is None:
        raise RoomBookingError('Booking not found.')
    is_admin = acting_user.is_superuser or acting_user.role == User.Role.ADMIN
    if booking.member_id != acting_user.pk and not is_admin:
        raise RoomBookingError('You can only cancel your own study room bookings.')
    if booking.status == RoomBooking.Status.CANCELLED:
        raise RoomBookingError('This booking is already cancelled.')

    booking.status = RoomBooking.Status.CANCELLED
    booking.save(update_fields=['status'])
    return booking


def get_week_start(target_date: date | None = None) -> date:
    """Return the Monday of the week containing target_date (or today)."""
    ref = target_date or timezone.localdate()
    return ref - timedelta(days=ref.weekday())


def build_weekly_room_grid(room: Room | None, week_start: date, current_user: User) -> dict:
    """Build a 7-day x hourly (08:00-20:00) weekly availability grid for a study room."""
    today = timezone.localdate()
    week_dates = [week_start + timedelta(days=offset) for offset in range(7)]
    hours = list(range(8, 20))  # 08:00..19:00 slots (up to 20:00 end)

    bookings_by_date: dict[date, list[RoomBooking]] = {d: [] for d in week_dates}
    if room is not None:
        bookings = (
            RoomBooking.objects.filter(
                room=room,
                date__range=(week_dates[0], week_dates[-1]),
                status=RoomBooking.Status.CONFIRMED,
            )
            .select_related('member')
            .order_by('date', 'start_time')
        )
        for booking in bookings:
            bookings_by_date.setdefault(booking.date, []).append(booking)

    rows = []
    for hour in hours:
        slot_start = time(hour, 0)
        slot_end = time(hour + 1, 0)
        cells = []
        for day in week_dates:
            matched = None
            for b in bookings_by_date.get(day, []):
                if b.start_time < slot_end and b.end_time > slot_start:
                    matched = b
                    break
            if matched is not None:
                is_mine = matched.member_id == current_user.pk
                cells.append({
                    'date': day,
                    'date_iso': day.isoformat(),
                    'start_str': f'{hour:02d}:00',
                    'end_str': f'{hour + 1:02d}:00',
                    'state': 'mine' if is_mine else 'booked',
                    'booking': matched,
                })
            elif day < today:
                cells.append({
                    'date': day,
                    'date_iso': day.isoformat(),
                    'start_str': f'{hour:02d}:00',
                    'end_str': f'{hour + 1:02d}:00',
                    'state': 'past',
                    'booking': None,
                })
            else:
                cells.append({
                    'date': day,
                    'date_iso': day.isoformat(),
                    'start_str': f'{hour:02d}:00',
                    'end_str': f'{hour + 1:02d}:00',
                    'state': 'available',
                    'booking': None,
                })
        rows.append({
            'label': f'{slot_start:%H:%M} - {slot_end:%H:%M}',
            'start_str': f'{hour:02d}:00',
            'cells': cells,
        })

    return {
        'week_start': week_start,
        'week_end': week_dates[-1],
        'prev_week': (week_start - timedelta(days=7)).isoformat(),
        'next_week': (week_start + timedelta(days=7)).isoformat(),
        'week_dates': week_dates,
        'today': today,
        'rows': rows,
    }
