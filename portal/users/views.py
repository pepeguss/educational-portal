from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.views.decorators.debug import sensitive_post_parameters


@sensitive_post_parameters('password')
def login_view(request):
    if request.user.is_authenticated:
        return redirect('player:index')
    if request.method == 'POST':
        username = request.POST.get('username', '')
        password = request.POST.get('password')
        user = authenticate(request, username=username, password=password)
        if user:
            login(request, user)
            return redirect('player:index')
        return render(request, 'users/login.html', {
            'username': username,
            'login_error': 'Неверный логин или пароль.',
        })
    return render(request, 'users/login.html')

@login_required
def logout_view(request):
    logout(request)
    return redirect('users:login')
