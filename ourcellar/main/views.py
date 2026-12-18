from django.shortcuts import redirect, render, reverse
from django.contrib.auth import logout
from help.views import initialise_user


# Create your views here.
def root_landing(request):
    if request.user.is_authenticated:
        return redirect('cellar:home')
    return redirect('login')


def home(request):
    initialise_user(request)
    return render(request, "main/home.html")

def logout_view(request):
    request.session.clear()
    logout(request)
    return render(request, "main/home.html")
