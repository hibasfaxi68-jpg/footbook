"""Seed a sample FootBook catalogue so a fresh public site is not empty.

Run once from the project folder:

    python seed_demo.py

What it adds (only when the database has no fields yet):
- three owner accounts and two player accounts with random passwords
  (printed once at the end, never stored in the code);
- eight sample pitches across Tunisia with photos copied from
  seed_assets/fields/ into uploads/fields/;
- opening hours for all seven days;
- a few completed bookings with player reviews so ratings show on the cards.

These are sample listings for demonstration. Replace them with real
verified venues before promoting the site to the public.
"""
import os
import secrets
import shutil
from datetime import timedelta

from werkzeug.security import generate_password_hash

from app import app, db, tunis_now
from booking_rules import booking_amounts
from database import Booking, Field, FieldAvailability, Owner, Review

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SEED_PHOTOS = os.path.join(BASE_DIR, "seed_assets", "fields")
FIELD_UPLOADS = os.path.join(BASE_DIR, "uploads", "fields")

OWNERS = {
    "yasmine": ("Yasmine Trabelsi", "yasmine@arenasport.tn"),
    "karim": ("Karim Ben Salah", "karim@greenpitch.tn"),
    "sofiane": ("Sofiane Gharbi", "sofiane@capstadium.tn"),
}

CLIENTS = {
    "amine": ("Amine Chaabane", "amine@footbook.ai"),
    "leila": ("Leila Mansouri", "leila@footbook.ai"),
}

# owner, name, type, city, address, lat, lng, length, width, capacity, price,
# open, close, photo source, photo file, description
FIELDS = [
    ("yasmine", "Arena Sport Tunis", "Football 5v5", "Tunis",
     "Avenue de l'Indépendance, Ariana 2091", 36.8665, 10.1968, 40, 20, 10, 60,
     "08:00", "23:30", "nightStadium.jpg", "arena-sport-tunis.jpg",
     "Floodlit 5v5 arena with FIFA Quality turf, covered changing rooms and a small stand "
     "for spectators. Ball included in every slot."),
    ("karim", "Green Pitch La Marsa", "Football 6v6", "La Marsa",
     "Route de Gammarth, La Marsa 2070", 36.8768, 10.3245, 44, 22, 12, 75,
     "07:00", "23:00", "turfLights.jpg", "green-pitch-la-marsa.jpg",
     "Seaside 6v6 pitch with fresh third-generation turf, LED lighting and a café terrace "
     "two metres from the touchline."),
    ("yasmine", "Stade du Lac 5v5", "Football 5v5", "Tunis",
     "Rue du Lac Léman, Les Berges du Lac 2, 1053", 36.841, 10.2305, 30, 15, 10, 55,
     "09:00", "22:30", "aerialMatch.jpg", "stade-du-lac-5v5.jpg",
     "Compact 5v5 cage in the business district. Ideal for after-work games, with fast "
     "online check-in."),
    ("sofiane", "Sousse Coastal Turf", "Football 7v7", "Sousse",
     "Boulevard 7 Novembre, Sousse 4000", 35.8256, 10.6369, 50, 25, 14, 50,
     "08:00", "23:00", "coastal.jpg", "sousse-coastal-turf.jpg",
     "Full-size 7v7 turf five minutes from the beach, with goalkeeper kits available and a "
     "covered bench area."),
    ("sofiane", "Sfax City Arena", "Football 6v6", "Sfax",
     "Route de Tunis Km 4, Sfax 3000", 34.7406, 10.7603, 42, 21, 12, 45,
     "08:00", "23:00", "aerialGame.jpg", "sfax-city-arena.jpg",
     "Neighbourhood arena with two pitches, a training wall and evening league nights every "
     "Thursday."),
    ("karim", "Monastir Futsal Hall", "Futsal", "Monastir",
     "Avenue Habib Bourguiba, Monastir 5000", 35.778, 10.826, 28, 14, 8, 40,
     "09:00", "22:00", "futsal.jpg", "monastir-futsal-hall.jpg",
     "Indoor futsal court with sprung flooring, low-bounce surface and permanent airflow. "
     "Playable in any weather."),
    ("yasmine", "Bizerte North Field", "Football 6v6", "Bizerte",
     "Corniche de Bizerte, 7000", 37.2746, 9.8628, 46, 23, 12, 42,
     "08:00", "22:00", "modernStadium.jpg", "bizerte-north-field.jpg",
     "Harbour-view 6v6 pitch with brand new turf laid this season and free parking for six "
     "cars."),
    ("sofiane", "Nabeul Olive Pitch", "Football 5v5", "Nabeul",
     "Route de Hammamet, Nabeul 8000", 36.451, 10.735, 38, 19, 10, 38,
     "08:00", "21:30", "centerCircle.jpg", "nabeul-olive-pitch.jpg",
     "Family-run pitch between the olive groves. Quiet, affordable and always well watered "
     "before kickoff."),
]

# field index, client, rating, comment, days ago
REVIEWS = [
    (0, "amine", 5, "Turf is in perfect condition and the floodlights make late games easy. Owner replies fast.", 12),
    (0, "leila", 4, "Great surface. Changing rooms get busy around 20:00, otherwise excellent.", 9),
    (1, "amine", 5, "Best pitch near the coast. The café terrace is a nice touch after the match.", 15),
    (1, "leila", 4, "Premium feel and clean facilities. Slightly pricey but worth it for a final.", 8),
    (2, "amine", 4, "Perfect for after-work 5v5. Booking took less than a minute.", 6),
    (3, "leila", 5, "Huge pitch, keeper kits provided, and the fence keeps the ball in play.", 11),
    (4, "amine", 4, "Thursday league night is well organised. Two pitches means no waiting.", 7),
    (5, "leila", 5, "Indoor court saved our rainy week. Fast, low bounce, very clean.", 10),
    (6, "amine", 4, "New turf and a great harbour view. Would book again.", 5),
    (7, "leila", 5, "Unbeatable price and the family running it is very welcoming.", 4),
]


def main():
    with app.app_context():
        if Field.query.first() is not None:
            print("Database already has fields. Nothing to seed.")
            return

        os.makedirs(FIELD_UPLOADS, exist_ok=True)
        passwords = {}

        def add_user(name, email, role):
            password = secrets.token_urlsafe(12)
            user = Owner(name=name, email=email, national_id="", role=role,
                         password_hash=generate_password_hash(password),
                         email_verified=True, language="en")
            db.session.add(user)
            db.session.flush()
            passwords[email] = password
            return user

        owners = {key: add_user(name, email, "owner") for key, (name, email) in OWNERS.items()}
        clients = {key: add_user(name, email, "client") for key, (name, email) in CLIENTS.items()}

        fields = []
        for (owner_key, name, field_type, city, address, lat, lng, length, width, capacity,
             price, opens, closes, photo_src, photo_dst, description) in FIELDS:
            shutil.copyfile(os.path.join(SEED_PHOTOS, photo_src), os.path.join(FIELD_UPLOADS, photo_dst))
            field = Field(owner_id=owners[owner_key].id, name=name, field_type=field_type,
                          city=city, address=address, latitude=lat, longitude=lng,
                          length_m=length, width_m=width, capacity=capacity, price_tnd=price,
                          photo=photo_dst, description=description, is_published=True)
            db.session.add(field)
            db.session.flush()
            for weekday in range(7):
                db.session.add(FieldAvailability(field_id=field.id, weekday=weekday,
                                                 opens_at=opens, closes_at=closes))
            fields.append(field)

        now = tunis_now()
        for index, client_key, rating, comment, days_ago in REVIEWS:
            field = fields[index]
            start = (now - timedelta(days=days_ago)).replace(hour=19, minute=0, second=0, microsecond=0)
            total, advance, remaining = booking_amounts(field.price_tnd, 2)
            booking = Booking(field_id=field.id, client_id=clients[client_key].id, start_at=start,
                              duration_hours=2, players=min(10, field.capacity), total_tnd=total,
                              advance_tnd=advance, remaining_tnd=remaining, advance_paid=True,
                              onsite_paid=True, status="completed",
                              created_at=start - timedelta(days=3))
            db.session.add(booking)
            db.session.flush()
            db.session.add(Review(booking_id=booking.id, field_id=field.id,
                                  client_id=clients[client_key].id, rating=rating, comment=comment,
                                  created_at=start + timedelta(days=1)))
        db.session.commit()

        print(f"Seeded {len(fields)} sample pitches, {len(owners)} owners, {len(clients)} players, {len(REVIEWS)} reviews.")
        print("Generated account passwords (save them now, they are not shown again):")
        for email, password in passwords.items():
            print(f"  {email}  {password}")
        print("These are sample listings. Replace them with real verified venues before promoting the site.")


if __name__ == "__main__":
    main()
