# -*- coding: utf-8 -*-
"""Import-Export Admin Resources for accounts."""

# Python imports
import logging
import re

# Django imports
from django.contrib.auth.models import Group
from django.db.models import Q

# external imports
from import_export import fields, resources, widgets

# app imports
from .models import Account, Cohort, Programme, School, Section, TermDate, Year

logger = logging.getLogger(__name__)


def _none(value):
    """Do nothing but pass through."""
    return value


def _user_from_email(value):
    """Extract a username from an email address."""
    ret = value.split("@")[0].strip().lower()
    return ret


def _fname_from_name(value):
    """Return the first Word in the value."""
    if "," in value:  # Assume last_name, name (initial)
        words = [x.strip() for x in value.split(",")]
        first_names = [x.strip() for x in words[1].split(" ")]
        return first_names[0].title()
    else:
        words = [x for x in value.split(" ") if x != ""]
    return words[0].title()


def _lname_from_name(value):
    """Return the last Word in the value."""
    if "," in value:  # Assume last_name, name (initial)
        words = [x.strip() for x in value.split(",")]
        return words[0].title()
    else:
        words = [x for x in value.split(" ") if x != ""]
    return words[-1].title()


def _year_from_code(value):
    """Return a Cohort from a term code"""
    return int(re.search("\\d+", str(value)).group()[0])


class UsernameFKWidget(widgets.ForeignKeyWidget):
    """Foreign Key widget that allows a callback inside clean() method.

    Attributes:
        name_pat (Pattern): Compiled regex pattern for extracting usernames from parentheses.
        process (callable): Function to process values during import.

    Examples:
        >>> widget = UsernameFKWidget(Account, 'username')
        >>> widget.clean('John Smith (jsmith)')
        <Account: jsmith>
    """

    name_pat = re.compile(r"\((.*)\)")

    def __init__(self, *args, **kargs):
        """Initialise UsernameFKWidget with processing callback.

        Keyword Parameters:
            *args: Variable length argument list.
            process (callable): Function to process values during import. Defaults to name2username.
            **kargs: Arbitrary keyword arguments.
        """
        self.process = kargs.pop("process", self.name2username)
        super().__init__(*args, **kargs)

    def clean(self, value, row=None, *args, **kwargs):
        """Clean the value by trying to match each possible scheme."""
        value = self.process(value)
        return super().clean(value, row, *args, **kwargs)

    def name2username(self, name):
        """Try various ways to get a valid username.

        Attempts to extract or infer a username from various name formats:
        1) Look for text within () and assume that contains a username
        2) Look for a comma and assume that divides first name from last name
        3) Look for words and if more than 1 word, assume that it is first name last name
        4) If only 1 word, assume it is a user id

        Args:
            name: The name string to process.

        Returns:
            (str): The username extracted or inferred from the name.
        """
        name = str(name)
        match = self.name_pat.search(name)
        if match:
            return match.group(1).lower()
        try:
            name = int(name)
            if name < 200000000:
                raise ValueError("numeric id < 2 billion not a student number")
            student = Account.objects.get(number=name)
            return student.username
        except ValueError:
            pass
        if "," in name:
            parts = name.split(",")
            firstname = parts[1].strip()
            surname = parts[0].strip()
        else:
            parts = [x for x in name.split(" ") if x != ""]
            if len(parts) < 2:
                return str.lower(name)
            if parts[0] in ["Mr", "Mrs", "Dr", "Prof", "Miss", "Ms"]:
                parts = parts[1:]
            firstname = parts[0]
            surname = parts[-1]
        possible = Account.objects.filter(first_name=firstname, last_name__contains=surname)
        logger.debug(f"{firstname=} {surname=} {possible.count()=}")
        if possible.count() == 1:
            return possible.first().username
        elif possible.count() == 2:
            return possible.filter(is_superuser=False).first().username
        else:
            return name

    def render(self, value, obj=None, **kwargs):
        """Save the user as display name."""
        if value is None:
            return ""
        return getattr(value, "display_name", "Oops!")


def name2username(name):
    """Try various ways to get a valid username.

    Attempts to extract or infer a username from various name formats:
    1) Look for text within () and assume that contains a username
    2) Look for a comma and assume that divides first name from last name
    3) Look for words and if more than 1 word, assume that it is first name last name
    4) If only 1 word, assume it is a user id

    Args:
        name: The name string to process.

    Returns:
        (str): The username extracted or inferred from the name.
    """
    name_pat = re.compile(r"\((.*)\)")
    name = str(name)
    match = name_pat.search(name)
    if match:
        return match.group(1).lower()
    try:
        name = int(name)
        if name < 200000000:
            raise ValueError("numeric id < 2 billion not a student number")
        student = Account.objects.get(number=name)
        return student.username
    except ValueError:
        pass

    if "," in name:
        parts = name.split(",")
        firstname = parts[1].strip()
        surname = parts[0].strip()
    else:
        parts = [x for x in name.split(" ") if x != ""]
        if len(parts) < 2:
            return str.lower(name)
        if parts[0] in ["Mr", "Mrs", "Dr", "Prof", "Miss", "Ms"]:
            parts = parts[1:]
        firstname = parts[0]
        surname = parts[-1]
    possible = Account.objects.filter(first_name=firstname, last_name__contains=surname)
    if possible.count() == 1:
        return possible.all()[0].username
    else:
        return name


class StrippedCharWidget(widgets.CharWidget):
    """Hacked to make sure usernames don't have leading or trailing space spaces."""

    def clean(self, value, row=None, *args, **kwargs):
        """Simply strips white space from the FKey before calling the parent."""
        return super().clean(value, row, *args, **kwargs).strip()


class NaturalKeyForeignKeyWidget(widgets.ForeignKeyWidget):
    """Generic ForeginKeyWidget that uses a model's natural key from the django serialisation code."""

    def clean(self, value, row=None, *args, **kwargs):
        """Do a lookup attempting to match code or name."""
        return Year.objects.get_by_natural_key(value)

    def render(self, value, obj=None, **kwargs):
        """Export an object by it's natural key."""
        if value is None:
            return ""
        nk = value.natural_key()
        match nk:
            case str():
                return nk
            case tuple(), list():
                return "|".join(str(part) for part in value.natural_key())
            case _:
                raise TypeError(f"Cannot work out how to format natural_key {nk} for {value}")


class YearWidget(NaturalKeyForeignKeyWidget):
    """Look up a year of study by numeric level or name."""

    def clean(self, value, row=None, *args, **kwargs):
        """Resolve a numeric level or year name, allowing empty values."""
        if value is None:
            return None
        value = str(value).strip()
        if not value:
            return None
        lookup = Q(name=value)
        try:
            level = int(value)
        except ValueError:
            pass
        else:
            lookup |= Q(level=level)
        year = Year.objects.filter(lookup).last()
        if year is None:
            raise ValueError(f"Year '{value}' could not be resolved to a study level or year name.")
        return year


class ProgrammeWidget(widgets.ForeignKeyWidget):
    """Import export ediget that looks up programmes by name or code."""

    def clean(self, value, row=None, *args, **kwargs):
        """Do a lookup attempting to match code or name."""
        value = str(value).strip()
        qs = Programme.objects.filter(Q(code=value) | Q(name=value))
        if qs.count() < 1:
            description = str(row.get("Prog_Desc", "")).strip() if row is not None else ""
            if value and description:
                return Programme.objects.create(code=value, name=description)
            return None
        return qs.last()


class SchoolWidget(widgets.ForeignKeyWidget):
    """Import export ediget that looks up programmes by name or code."""

    def clean(self, value, row=None, *args, **kwargs):
        """Do a lookup attempting to match code or name."""
        qs = School.objects.filter(Q(code=value) | Q(name__contains=value))
        if qs.count() < 1:
            return None
        return qs.last()


class ProgrammesWidget(widgets.ManyToManyWidget):
    """Import Export Wdiget that understands lists of programmes."""

    def clean(self, value, row=None, **kwargs):
        """Do a lookup attempting to match code or name."""
        if not value:
            return Programme.objects.none()
        if isinstance(value, (float, int)):
            ids = [int(value)]
        else:
            ids = value.split(self.separator)
            ids = filter(None, [i.strip() for i in ids])

        qs = Programme.objects.filter(Q(code__in=ids) | Q(name__in=ids))
        if qs.count() < 1:
            return None
        return qs.all()


class AccountWidget(widgets.ForeignKeyWidget):
    """Try to match a user account."""

    display_name_pattern = re.compile(r"(?P<last_name>[^\,]+)\,(?P<first_name>[^\(]+)$")
    given_name_pattern = re.compile(r"(?P<last_name>[^\,]+)\,(?P<givenName>[^\(]+)\((?P<first_name>[^)]+)\)")

    def __init__(self, *args, staff_only=False, exclude_superusers=False, **kwargs):
        """Initialise the widget with optional staff and superuser restrictions."""
        self.staff_only = staff_only
        self.exclude_superusers = exclude_superusers
        super().__init__(*args, **kwargs)

    def clean(self, value, row=None, *args, **kwargs):
        """Attempt to match to a user account."""
        if not value:
            return None
        value = str(value).strip()

        # Try matching by number or username
        account = self._match_by_number_or_username(value)
        if account:
            return account

        # Build initials and formal names lookup
        initials, formal_names = self._build_initials_and_formal_names()

        # Try matching by initials or formal names
        account = self._match_by_initials_or_formal_names(value, initials, formal_names)
        if account:
            return account

        # Try matching by display name or given name
        account = self._match_by_name_pattern(value)
        if account:
            return account

        # Try matching by first and last name
        account = self._match_by_first_last_name(value)
        if account:
            return account

        # Staff imports may use an unrecognised forename or title with a valid surname.
        return self._match_staff_by_surname(value)

    def _match_by_number_or_username(self, value):
        """See if value can be interpreted as a SID or username."""
        try:
            value = int(value)
            qs = self._account_queryset().filter(number=value)
        except (TypeError, ValueError):
            qs = self._account_queryset().filter(username__iexact=value)
        return qs.first() if qs.exists() else None

    def _account_queryset(self):
        """Return the accounts eligible for matching."""
        accounts = Account.objects.all()
        if not self.staff_only:
            return accounts
        if self.exclude_superusers:
            return accounts.filter(is_staff=True, is_superuser=False)
        return accounts.filter(Q(is_staff=True) | Q(is_superuser=True))

    def _build_initials_and_formal_names(self):
        """Builtables of staff initials and formal names."""
        initials = {}
        formal_names = {}
        accounts = self._account_queryset()
        if not self.staff_only:
            accounts = accounts.filter(Q(is_staff=True) | Q(is_superuser=True))
        for staff in accounts:
            initials[staff.initials.casefold()] = staff
            formal_names[staff.formal_name.casefold()] = staff
        return initials, formal_names

    def _match_by_initials_or_formal_names(self, value, initials, formal_names):
        """Lookup tables of initials or formal names for a match."""
        value = value.casefold()
        return initials.get(value) or formal_names.get(value)

    def _match_by_name_pattern(self, value):
        """Match user by given name regexp."""
        pattern = self.given_name_pattern if "(" in value else self.display_name_pattern
        match = pattern.match(value)
        if match:
            lookup = {f"{field}__iexact": field_value.strip() for field, field_value in match.groupdict().items()}
            qs = self._account_queryset().filter(**lookup)
            return qs.first() if qs.exists() else None
        return None

    def _match_by_first_last_name(self, value):
        """Match by first and last names."""
        normalised_value = " ".join(value.split()).casefold()
        matches = [
            account
            for account in self._account_queryset()
            if " ".join(f"{account.first_name} {account.last_name}".split()).casefold() == normalised_value
        ]
        return matches[0] if len(matches) == 1 else None

    def _match_staff_by_surname(self, value):
        """Match a unique staff or superuser account by the last word as surname."""
        if not self.staff_only:
            return None
        surname = value.split()[-1]
        matches = self._account_queryset().filter(last_name__iexact=surname)
        return matches.first() if matches.count() == 1 else None


class AccountsWidget(widgets.ManyToManyWidget):
    """An import-export widget that understands lists of user names."""

    def clean(self, value, row=None, **kwargs):
        """Perform lookups to match lists of user names or IDs."""
        if not value:
            return Account.objects.none()

        ids = self._parse_ids(value)
        accounts = self._get_accounts_by_number(ids) or self._get_accounts_by_username(ids)

        if accounts.exists():
            return accounts
        return self._get_accounts_by_name(ids)

    def _parse_ids(self, value):
        """Parse and clean the input value into a list of IDs."""
        if isinstance(value, (float, int)):
            return [int(value)]
        return filter(None, [i.strip() for i in value.split(self.separator)])

    def _get_accounts_by_number(self, ids):
        """Attempt to retrieve accounts by student number."""
        try:
            return Account.objects.filter(number__in=[int(i) for i in ids])
        except (TypeError, ValueError):
            return None

    def _get_accounts_by_username(self, ids):
        """Attempt to retrieve accounts by username."""
        return Account.objects.filter(username__in=ids)

    def _get_accounts_by_name(self, ids):
        """Retrieve accounts by parsing names."""
        pks = self._match_names_to_pks(ids)
        return Account.objects.filter(pk__in=pks)

    def _match_names_to_pks(self, ids):
        """Match names to primary keys."""
        pks = []
        initials, formal_names = self._build_name_lookup()

        for value in ids:
            if "," in value:  # last_name, first_name
                pks.extend(self._match_last_first_name(value))
            elif value in initials:  # Staff member initials
                pks.append(initials[value])
            elif value in formal_names:  # Staff member formal names
                pks.append(formal_names[value])
            else:  # first_name initials last_name
                pks.extend(self._match_first_last_name(value))
        return pks

    def _build_name_lookup(self):
        """Build lookup dictionaries for initials and formal names."""
        initials = {}
        formal_names = {}
        for staff in Account.objects.filter(is_staff=True):
            initials[staff.initials] = staff.pk
            formal_names[staff.formal_name] = staff.pk
        return initials, formal_names

    def _match_last_first_name(self, value):
        """Match accounts by last name, first name."""
        last_name, first_name = value.split(",")
        return Account.objects.filter(last_name=last_name.strip(), first_name=first_name.strip()).values_list(
            "pk", flat=True
        )

    def _match_first_last_name(self, value):
        """Match accounts by first name, last name."""
        values = [x for x in value.split(" ") if x]
        if values:
            first_name, last_name = values[0], values[-1]
            return Account.objects.filter(last_name=last_name, first_name=first_name).values_list("pk", flat=True)
        return []


class UserResource(resources.ModelResource):
    """Import Export resource class for Account objects."""

    groups = fields.Field(
        column_name="groups",
        attribute="groups",
        widget=widgets.ManyToManyWidget(Group, ";", "name"),
    )
    school = fields.Field(
        column_name="school",
        attribute="school",
        widget=SchoolWidget(School, "code"),
    )
    programme = fields.Field(
        column_name="programme",
        attribute="programme",
        widget=ProgrammeWidget(Programme, "code"),
    )
    year = fields.Field(
        column_name="year",
        attribute="year",
        widget=YearWidget(Year, "id"),
    )

    apt = fields.Field(
        column_name="apt",
        attribute="apt",
        widget=AccountWidget(Account, "display_name", staff_only=True),
        readonly=True,
    )
    username = fields.Field(column_name="username", attribute="username", widget=StrippedCharWidget())
    section = fields.Field(
        column_name="section",
        attribute="section",
        widget=widgets.ForeignKeyWidget(Section, "name"),
    )

    class Meta:
        model = Account
        fields = (
            "username",
            "apt",
            "title",
            "first_name",
            "last_name",
            "email",
            "groups",
            "mark_count",
            "mark",
            "students",
            "is_staff",
            "is_superuser",
            "number",
            "programme",
            "school",
            "year",
            "section",
            "registration_status",
        )
        import_id_fields = ["username"]

    field_mappings = {
        "username": {
            "username": _none,
            "Email Address": _user_from_email,
            "Email_Address": _user_from_email,
            "Email": _user_from_email,
            "ISS_Email": _user_from_email,
        },
        "email": {
            "email": _none,
            "Email Address": _none,
            "Email_Address": _none,
            "Email": _none,
            "ISS_Email": _none,
        },
        "number": {
            "number": _none,
            "SID": _none,
            "Student_ID": _none,
            "Student ID": _none,
            "ID": _none,
        },
        "first_name": {
            "first_name": _none,
            "FName": _none,
            "First_Name": _none,
            "First Name": _none,
            "Student_Name": _fname_from_name,
            "Student Name": _fname_from_name,
        },
        "last_name": {
            "last_name": _none,
            "Last_Name": _none,
            "LName": _none,
            "Last Name": _none,
            "Student_Name": _lname_from_name,
            "Student Name": _lname_from_name,
        },
        "programme": {"programme": _none, "Programme": _none},
        "school": {"school": _none, "School": _none, "Dept": _none},
        "year": {
            "year": _none,
            "Year": _none,
            "Class": _none,
            "Student_Year": _none,
            "Modulecode": _year_from_code,
        },
        "section": {"section": _none, "Section": _none},
        "registration_status": {
            "registration_status": _none,
            "Registration Status": _none,
            "ESTS_Code": _none,
            "ESTS": _none,
        },
        #        "apt": {"apt": _none, "tutor": _none, "Tutor Name": _none},
    }

    def before_import(self, dataset, **kwargs):
        """Prepare dataset before import by adding username field if missing.

        Args:
            dataset: The tablib dataset to import.

        Keyword Parameters:
            **kwargs: Additional keyword arguments.
        """
        # mimic a 'dynamic field' - i.e. append field which exists on
        # Book model, but not in dataset
        if "username" not in dataset.headers:
            dataset.headers.append("username")
        super().before_import(dataset, **kwargs)

    def before_import_row(self, row, **kwargs):
        """Reject non-empty APT values which do not identify a staff account."""
        super().before_import_row(row, **kwargs)
        self._resolve_apt(row.get("apt"))

    def import_row(self, row, instance_loader, using_transactions=True, dry_run=False, **kwargs):
        """Match up bad fields."""
        # sortout fields:
        for field, mappings in self.field_mappings.items():
            for col, func in mappings.items():
                if col in row:
                    row[field] = func(row[col])
                    break

        if ("Class" in row or "CRN" in row) and "groups" not in row:  # Setup a group
            row["groups"] = "Student"
        if "groups" in row and row["groups"] is not None and "Instructor" in row["groups"]:
            row["is_staff"] = 1
        for bad_field in [
            "mark_count",
            "mark",
            "students",
        ]:  # remove calculated fields from import
            if bad_field in row:
                del row[bad_field]

        return super(UserResource, self).import_row(
            row,
            instance_loader,
            using_transactions=using_transactions,
            dry_run=dry_run,
            **kwargs,
        )

    def after_save_instance(self, instance, row, **kwargs):
        """Create related tutorial assignments and module enrolments."""
        super().after_save_instance(instance, row, **kwargs)
        self._assign_tutorial_group(instance, row)

        module_code = self._normalise_module_code(row.get("Modulecode"))
        if not module_code:
            return

        # Local imports avoid a model import cycle: minerva.models imports Account.
        # external imports
        from minerva.models import Module, ModuleEnrollment, StatusCode

        modules = Module.objects.filter(code=module_code)
        term = self._spreadsheet_text(row.get("Term"))
        crn = self._spreadsheet_text(row.get("CRN"))
        if term:
            modules = modules.filter(year__name=term)
        if crn:
            modules = modules.filter(courseId=crn)
        module = modules.get()

        if not instance.is_active:
            instance.is_active = True
            instance.save(update_fields=["is_active"])

        defaults = {}
        status_code = self._spreadsheet_text(row.get("RSTS"))
        if status_code:
            defaults["status"] = StatusCode.objects.get(code=status_code)

        enrolment_modules = [module, *module.sub_modules.all()]
        for enrolment_module in enrolment_modules:
            ModuleEnrollment.objects.update_or_create(
                module=enrolment_module,
                student=instance,
                defaults=defaults,
            )

    def _assign_tutorial_group(self, student, row):
        """Assign a student to the tutorial group identified by the imported APT."""
        apt_value = self._spreadsheet_text(row.get("apt"))
        if not apt_value or student.year is None or student.year.level is None or student.year.level < 1:
            return

        tutor = self._resolve_apt(apt_value, row=row)

        # Local imports avoid the tutorial models importing this resource through Account.
        # external imports
        from tutorial.models import Tutorial, TutorialAssignment

        existing_assignment = (
            TutorialAssignment.objects.filter(student=student).select_related("tutorial__cohort").first()
        )
        cohort = existing_assignment.tutorial.cohort if existing_assignment is not None else None
        if cohort is None:
            cohort_name = self._first_year_cohort(row.get("Term"), student.year.level)
            if cohort_name is None:
                return
            cohort, _ = Cohort.objects.get_or_create(name=cohort_name)

        tutorial_code = f"_{tutor.initials}_{cohort.name}"
        tutorial, _ = Tutorial.objects.get_or_create(
            code=tutorial_code,
            defaults={"tutor": tutor, "cohort": cohort},
        )
        tutorial_updates = []
        if tutorial.tutor_id != tutor.pk:
            tutorial.tutor = tutor
            tutorial_updates.append("tutor")
        if tutorial.cohort_id != cohort.pk:
            tutorial.cohort = cohort
            tutorial_updates.append("cohort")
        if tutorial_updates:
            tutorial.save(update_fields=tutorial_updates)

        TutorialAssignment.objects.update_or_create(student=student, defaults={"tutorial": tutorial})

    def _resolve_apt(self, value, row=None):
        """Resolve a non-empty APT value or reject it as an import error."""
        value = self._spreadsheet_text(value)
        if not value:
            return None

        tutor = self.fields["apt"].widget.clean(value, row=row)
        if tutor is None:
            raise ValueError(f"APT '{value}' could not be resolved to a staff account.")
        return tutor

    @classmethod
    def _first_year_cohort(cls, term, level):
        """Infer the academic cohort in which a student entered level 1."""
        term = cls._spreadsheet_text(term)
        if not re.fullmatch(r"\d{6}", term):
            return None

        years_since_level_one = {1: 0, 2: 1, 3: 2, 4: 3, 5: 3}.get(level)
        if years_since_level_one is None:
            return None
        return str(int(term) - (101 * years_since_level_one))

    @staticmethod
    def _spreadsheet_text(value):
        """Normalise identifiers read from spreadsheet number cells."""
        if value is None:
            return ""
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value).strip()

    @classmethod
    def _normalise_module_code(cls, value):
        """Remove an exam suffix and restore shortened master's module codes."""
        module_code = cls._spreadsheet_text(value)
        match = re.fullmatch(r"([A-Za-z]+5\d{3}M)(?:\d{2})?", module_code)
        if match:
            return match.group(1)

        match = re.fullmatch(r"([A-Za-z]+5\d{2})M\d{2}", module_code)
        if match:
            return f"{match.group(1)}0M"

        match = re.fullmatch(r"([A-Za-z]+\d{4})(?:\d{2})?", module_code)
        return match.group(1) if match else module_code


class GroupResource(resources.ModelResource):
    """Import Export Resource for Group objects."""

    class Meta:
        model = Group
        fields = ("name", "permissions")
        import_id_fields = ["name"]


class ProgrammeResource(resources.ModelResource):
    """Import Export Resource class for Programmes."""

    school = fields.Field(
        column_name="school",
        attribute="school",
        widget=SchoolWidget(School, "code"),
    )

    class Meta:
        model = Programme
        import_id_fields = ["code"]


class SchoolResource(resources.ModelResource):
    """Import Export Resource classes for School objects."""

    class Meta:
        model = School
        fields = ("code", "name")
        import_id_fields = ["code"]


class YearResource(resources.ModelResource):
    """Import Export Resource class for Year objects."""

    class Meta:
        model = Year
        import_id_fields = ["status", "name"]


class CohortResource(resources.ModelResource):
    """Import Export Resource classes for Cohort objects."""

    class Meta:
        model = Cohort
        fields = ("name",)
        import_id_fields = ["name"]


class SectionResource(resources.ModelResource):
    """Import Export Resource classes for Cohort objects."""

    class Meta:
        model = Section
        fields = ("name", "group_code", "group_set")
        import_id_fields = ["name"]


class TermDateResource(resources.ModelResource):
    """Import Export Resource for TermDate Objects."""

    class Meta:
        model = TermDate
        fields = ["id", "cohort", "week", "start"]
        import_id_fields = ["id"]

    cohort = fields.Field(
        column_name="cohort",
        attribute="cohort",
        widget=widgets.ForeignKeyWidget(Cohort, "name"),
    )
