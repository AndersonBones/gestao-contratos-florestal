from django.urls import path
from core.views.auth import login, me, logout

urlpatterns = [
    path("login", login),
    path("me", me),
    path("logout", logout),
]
