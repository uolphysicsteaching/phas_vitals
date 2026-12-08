PYTHON_SETUP	=	python setup.py

isort:
	find . -name '*.py' | xargs isort --profile django

spell:
	-find . -name '*.py' | xargs codespell -w

black: isort
	find . -name '*.py' | xargs black -l 119 -t py313

djhtml:
	djhtml apps/ templates/

check:
	python manage.py check

commit:	_commit

_commit: spell isort black djhtml check
	git add apps/
	git commit -a
	git push origin

restart:
	sudo systemctl restart eps_success
	sudo systemctl restart eps_success_celery
	sudo systemctl restart eps_success_celery_beat

stop:
	sudo systemctl stop eps_success
	sudo systemctl stop eps_success_celery
	sudo systemctl stop eps_success_celery_beat

FORCE:
