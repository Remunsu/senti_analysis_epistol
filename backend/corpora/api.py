from io import BytesIO
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.contrib.auth import authenticate, get_user_model, login, logout
from django.middleware.csrf import get_token
from django.core.files import File
from django.db.models import Avg, Count, Max, Q, Sum
from django.http import FileResponse, QueryDict
from django.utils.text import get_valid_filename
from django.utils.decorators import method_decorator
from django.views.decorators.clickjacking import xframe_options_exempt
from django_q.tasks import async_task
from rest_framework import status
from rest_framework.permissions import AllowAny, BasePermission, IsAuthenticated, SAFE_METHODS
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework import filters, mixins, viewsets
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.decorators import action
from .models import (
    SentimentAnalysisResult,
    SentimentAnalysisRun,
    Volume,
    Work,
)
from .serializers import (
    SentimentAnalysisRunSerializer,
    VolumeSerializer,
    WorkListSerializer,
    WorkDetailSerializer,
    format_work_date_values,
    get_pdf_kind,
)
from .services.sentiment_analyzer import get_model_display_name
from .services.djvu_outline import add_djvu_outline_to_pdf, extract_pdf_extra_pages
from .services.text_segments import (
    DEFAULT_MAX_SEGMENT_SIZE,
    DEFAULT_MIN_SEGMENT_SIZE,
)
from .services.tei_parser import parse_volume


def build_auth_payload(request):
    user = request.user

    return {
        "authenticated": user.is_authenticated,
        "user": (
            {
                "id": user.id,
                "username": user.get_username(),
                "is_staff": user.is_staff,
                "is_superuser": user.is_superuser,
            }
            if user.is_authenticated else None
        ),
        "csrf_token": get_token(request),
    }


class AuthStatusView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        return Response(build_auth_payload(request))


class AuthLoginView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        username = str(request.data.get("username") or "").strip()
        password = request.data.get("password") or ""

        if not username or not password:
            return Response(
                {"detail": "Введите логин и пароль"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = authenticate(request, username=username, password=password)

        if user is None:
            return Response(
                {"detail": "Неверный логин или пароль"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not user.is_active:
            return Response(
                {"detail": "Пользователь отключен"},
                status=status.HTTP_403_FORBIDDEN,
            )

        login(request, user)

        return Response(build_auth_payload(request))


class AuthRegisterView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        username = str(request.data.get("username") or "").strip()
        email = str(request.data.get("email") or "").strip()
        password = request.data.get("password") or ""
        password_confirm = request.data.get("password_confirm") or ""

        if not username or not email or not password or not password_confirm:
            return Response(
                {"detail": "Заполните все поля"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if password != password_confirm:
            return Response(
                {"detail": "Пароли не совпадают"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if len(password) < 8:
            return Response(
                {"detail": "Пароль должен содержать не менее 8 символов"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        User = get_user_model()

        if User.objects.filter(username=username).exists():
            return Response(
                {"detail": "Пользователь с таким логином уже существует"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if User.objects.filter(email=email).exists():
            return Response(
                {"detail": "Пользователь с такой почтой уже существует"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = User.objects.create_user(username=username, email=email, password=password)
        login(request, user)

        return Response(build_auth_payload(request), status=status.HTTP_201_CREATED)


class AuthLogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        logout(request)

        return Response(build_auth_payload(request))


class StaffForUnsafeMethods(BasePermission):
    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True

        return request.user and request.user.is_authenticated and request.user.is_staff


class EditableModelViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [StaffForUnsafeMethods]


class VolumeViewSet(EditableModelViewSet, mixins.DestroyModelMixin):
    queryset = Volume.objects.annotate(works_count=Count("works")).order_by("number", "id")
    serializer_class = VolumeSerializer
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    pdf_source_extensions = {".pdf", ".djvu", ".djv"}

    def perform_destroy(self, instance):
        delete_volume_and_files(instance)

    @action(detail=True, methods=["post", "delete"], url_path="pdf")
    def pdf(self, request, pk=None):
        if request.method == "DELETE":
            return self.delete_pdf(request, pk)

        return self.upload_pdf(request, pk)

    def upload_pdf(self, request, pk=None):
        volume = self.get_object()
        source_file = request.FILES.get("file")

        if not source_file:
            return Response(
                {"detail": "Загрузите PDF или DJVU-файл"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        extension = Path(source_file.name).suffix.lower()

        if extension not in self.pdf_source_extensions:
            return Response(
                {"detail": "Можно загрузить только PDF, DJVU или DJV"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            save_volume_pdf(volume, source_file, extension)
        except DjvuConversionError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(VolumeSerializer(volume, context={"request": request}).data)

    def delete_pdf(self, request, pk=None):
        volume = self.get_object()

        if volume.facsimile_file:
            volume.facsimile_file.delete(save=False)
            volume.facsimile_file = ""
            volume.pdf_extra_pages = ""
            volume.save(update_fields=["facsimile_file", "pdf_extra_pages"])

        return Response(VolumeSerializer(volume, context={"request": request}).data)

    @method_decorator(xframe_options_exempt)
    @action(detail=True, methods=["get"], url_path="pdf-file")
    def pdf_file(self, request, pk=None):
        volume = self.get_object()

        if not volume.facsimile_file:
            return Response(
                {"detail": "Для тома не загружен PDF или DJVU"},
                status=status.HTTP_404_NOT_FOUND,
            )

        content_type = get_pdf_content_type(volume.facsimile_file.name)
        file_handle = volume.facsimile_file.open("rb")

        return FileResponse(
            file_handle,
            as_attachment=False,
            filename=Path(volume.facsimile_file.name).name,
            content_type=content_type,
        )

    @action(detail=True, methods=["post"], url_path="pdf-markers")
    def refresh_pdf_markers(self, request, pk=None):
        volume = self.get_object()

        if not volume.facsimile_file:
            return Response(
                {"detail": "Для тома не загружен PDF"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        update_volume_pdf_extra_pages(volume)

        return Response(VolumeSerializer(volume, context={"request": request}).data)


def get_pdf_content_type(file_name):
    extension = Path(file_name).suffix.lower()

    if extension == ".pdf":
        return "application/pdf"

    if extension in {".djvu", ".djv"}:
        return "image/vnd.djvu"

    return "application/octet-stream"


def parse_page_numbers(value, limit=200):
    pages = []
    seen = set()

    for part in re.split(r"[,\s;]+", str(value or "").strip()):
        if not part:
            continue

        range_match = re.match(r"^(\d+)[-–—](\d+)$", part)

        if range_match:
            start = int(range_match.group(1))
            end = int(range_match.group(2))
            lower = min(start, end)
            upper = max(start, end)

            for page in range(lower, upper + 1):
                if len(pages) >= limit:
                    return pages
                add_page_number(page, pages, seen)

            continue

        if part.isdigit():
            add_page_number(int(part), pages, seen)

        if len(pages) >= limit:
            return pages

    return pages


def add_page_number(page, pages, seen):
    if page < 1 or page in seen:
        return

    seen.add(page)
    pages.append(page)


def get_corrected_pdf_page(page, volume):
    offset = int(volume.pdf_page_offset or 0)
    extra_pages = parse_page_numbers(volume.pdf_extra_pages)
    corrected_page = max(1, page + offset)
    previous_page = 0
    attempts = 0

    while corrected_page != previous_page and attempts < len(extra_pages) + 2:
        previous_page = corrected_page
        corrected_page = max(
            1,
            page + offset + sum(1 for extra_page in extra_pages if extra_page <= previous_page),
        )
        attempts += 1

    return corrected_page


def build_work_pdf_fragment(work):
    if not work.volume.facsimile_file or get_pdf_kind(work.volume) != "pdf":
        return None, "Для произведения не загружен PDF тома"

    logical_pages = parse_page_numbers(work.pages)

    if not logical_pages:
        return None, "У произведения не указаны страницы"

    corrected_pages = [
        get_corrected_pdf_page(page, work.volume)
        for page in logical_pages
    ]

    try:
        with work.volume.facsimile_file.open("rb") as source_file:
            from pypdf import PdfReader, PdfWriter

            reader = PdfReader(source_file)
            writer = PdfWriter()
            pages_count = len(reader.pages)

            if pages_count < 1:
                return None, "PDF тома пустой"

            for page_number in sorted(set(corrected_pages)):
                if page_number < 1 or page_number > pages_count:
                    continue

                writer.add_page(reader.pages[page_number - 1])

            if len(writer.pages) < 1:
                return None, "Страницы произведения не найдены в PDF"

            output = BytesIO()
            writer.write(output)
            output.seek(0)

            return output, ""
    except Exception as exc:
        return None, str(exc) or "Не удалось собрать фрагмент PDF"


def delete_volume_and_files(volume):
    xml_file = volume.xml_file
    pdf_file = volume.facsimile_file

    volume.delete()

    if xml_file:
        xml_file.delete(save=False)

    if pdf_file:
        pdf_file.delete(save=False)


class DjvuConversionError(Exception):
    pass


def save_volume_pdf(volume, source_file, extension):
    if extension == ".pdf":
        if volume.facsimile_file:
            volume.facsimile_file.delete(save=False)

        volume.facsimile_file = source_file
        volume.save(update_fields=["facsimile_file"])
        update_volume_pdf_extra_pages(volume)
        return

    save_converted_djvu(volume, source_file)


def update_volume_pdf_extra_pages(volume):
    if not volume.facsimile_file:
        volume.pdf_extra_pages = ""
        volume.save(update_fields=["pdf_extra_pages"])
        return

    try:
        pdf_extra_pages = extract_pdf_extra_pages(Path(volume.facsimile_file.path))
    except Exception:
        pdf_extra_pages = ""

    volume.pdf_extra_pages = pdf_extra_pages
    volume.save(update_fields=["pdf_extra_pages"])


def save_converted_djvu(volume, source_file):
    ddjvu_path = shutil.which("ddjvu")

    if not ddjvu_path:
        raise DjvuConversionError(
            "Для загрузки DJVU установите DjVuLibre: нужна команда ddjvu для конвертации в PDF."
        )

    source_name = get_valid_filename(Path(source_file.name).stem) or "volume"
    pdf_name = f"{source_name}.pdf"

    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)
        input_path = temp_path / f"{source_name}{Path(source_file.name).suffix.lower()}"
        output_path = temp_path / pdf_name

        with input_path.open("wb") as target:
            for chunk in source_file.chunks():
                target.write(chunk)

        try:
            subprocess.run(
                [ddjvu_path, "-format=pdf", str(input_path), str(output_path)],
                check=True,
                capture_output=True,
                text=True,
            )
        except subprocess.CalledProcessError as exc:
            error_text = (exc.stderr or exc.stdout or "").strip()
            message = "Не удалось конвертировать DJVU в PDF"

            if error_text:
                message = f"{message}: {error_text}"

            raise DjvuConversionError(message) from exc

        try:
            add_djvu_outline_to_pdf(input_path, output_path)
        except Exception:
            pass

        try:
            pdf_extra_pages = extract_pdf_extra_pages(output_path)
        except Exception:
            pdf_extra_pages = ""

        with output_path.open("rb") as converted_pdf:
            if volume.facsimile_file:
                volume.facsimile_file.delete(save=False)

            volume.facsimile_file.save(pdf_name, File(converted_pdf), save=False)

    volume.pdf_extra_pages = pdf_extra_pages
    volume.save(update_fields=["facsimile_file", "pdf_extra_pages"])


class XMLUploadView(APIView):
    permission_classes = [StaffForUnsafeMethods]
    parser_classes = [MultiPartParser, FormParser]
    allowed_content_types = {"text/xml", "application/xml", "application/octet-stream", ""}
    max_file_size = 200 * 1024 * 1024

    def post(self, request):
        upload_mode = request.data.get("mode", "volume")
        xml_files = request.FILES.getlist("files") or request.FILES.getlist("file")
        if not xml_files:
            return Response(
                {"detail": "Загрузите один или несколько XML-файлов"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        invalid_files = [xml_file.name for xml_file in xml_files if not self.is_xml_file(xml_file)]

        if invalid_files:
            return Response(
                {"detail": f"Можно загружать только XML-файлы: {', '.join(invalid_files)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        oversized_files = [xml_file.name for xml_file in xml_files if xml_file.size > self.max_file_size]

        if oversized_files:
            return Response(
                {"detail": f"XML-файлы слишком большие: {', '.join(oversized_files)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        created_volumes = []
        created_works = []

        try:
            for xml_file in xml_files:
                volume = Volume.objects.create(xml_file=xml_file)
                created_volumes.append(volume)
                created_works.extend(parse_volume(volume))
        except Exception as exc:
            for volume in created_volumes:
                delete_volume_and_files(volume)

            return Response(
                {"detail": str(exc) or "Не удалось разобрать XML"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            {
                "mode": upload_mode,
                "volume": VolumeSerializer(created_volumes[0], context={"request": request}).data,
                "volumes": VolumeSerializer(created_volumes, many=True, context={"request": request}).data,
                "works": WorkListSerializer(created_works, many=True).data,
            },
            status=status.HTTP_201_CREATED,
        )

    def is_xml_file(self, xml_file):
        content_type = (xml_file.content_type or "").split(";", 1)[0].strip().lower()

        return (
            xml_file.name.lower().endswith(".xml") and
            content_type in self.allowed_content_types
        )


class WorkFilterMixin:
    multi_value_filter_fields = [
        "volume",
        "author",
        "recipient",
        "genre",
        "language",
        "place",
    ]

    def apply_work_filters(self, queryset, params):
        for field in self.multi_value_filter_fields:
            values = [value for value in params.getlist(field) if value != ""]
            excluded_values = [value for value in params.getlist(f"{field}_exclude") if value != ""]

            if field == "volume":
                values = self.clean_filter_values(values, numeric=True)
                excluded_values = self.clean_filter_values(excluded_values, numeric=True)

            if values:
                queryset = queryset.filter(**{f"{field}__in": values})

            if excluded_values:
                queryset = queryset.exclude(**{f"{field}__in": excluded_values})

        date_query = self.build_date_query(params)
        if date_query:
            queryset = queryset.filter(date_query)

        date_exclude_query = self.build_date_query(params, exclude=True)
        if date_exclude_query:
            queryset = queryset.exclude(date_exclude_query)

        number_query = self.build_range_query("number", params, numeric=True)
        if number_query:
            queryset = queryset.filter(number_query)

        number_exclude_query = self.build_range_query("number", params, numeric=True, exclude=True)
        if number_exclude_query:
            queryset = queryset.exclude(number_exclude_query)

        search_value = params.get("search", "")
        if search_value:
            queryset = queryset.filter(
                Q(title__icontains=search_value) |
                Q(title_short__icontains=search_value) |
                Q(title_desc__icontains=search_value) |
                Q(plain_text__icontains=search_value)
            )

        return queryset

    def build_range_query(self, field: str, params, numeric: bool = False, exclude: bool = False):
        suffix = "_exclude" if exclude else ""
        exact_values = self.clean_filter_values(params.getlist(f"{field}{suffix}"), numeric)
        range_values = params.getlist(f"{field}_range{suffix}")
        from_values = self.clean_filter_values(params.getlist(f"{field}_from{suffix}"), numeric)
        to_values = self.clean_filter_values(params.getlist(f"{field}_to{suffix}"), numeric)

        query = Q()

        if exact_values:
            query |= Q(**{f"{field}__in": exact_values})

        for value in range_values:
            if ".." not in value:
                continue

            from_value, to_value = value.split("..", 1)
            range_query = self.make_range_query(field, from_value, to_value, numeric)

            if range_query:
                query |= range_query

        max_length = max(len(from_values), len(to_values))

        for index in range(max_length):
            from_value = from_values[index] if index < len(from_values) else ""
            to_value = to_values[index] if index < len(to_values) else ""
            range_query = self.make_range_query(field, from_value, to_value, numeric)

            if range_query:
                query |= range_query

        return query

    def build_date_query(self, params, exclude: bool = False):
        suffix = "_exclude" if exclude else ""
        exact_values = self.clean_filter_values(params.getlist(f"date{suffix}"))
        range_values = params.getlist(f"date_range{suffix}")
        from_values = self.clean_filter_values(params.getlist(f"date_from{suffix}"))
        to_values = self.clean_filter_values(params.getlist(f"date_to{suffix}"))

        query = Q()

        for value in exact_values:
            query |= Q(date_from=value) | Q(date_to=value)

        for value in range_values:
            if ".." not in value:
                continue

            from_value, to_value = value.split("..", 1)
            range_query = self.make_date_overlap_query(from_value, to_value)

            if range_query:
                query |= range_query

        max_length = max(len(from_values), len(to_values))

        for index in range(max_length):
            from_value = from_values[index] if index < len(from_values) else ""
            to_value = to_values[index] if index < len(to_values) else ""
            range_query = self.make_date_overlap_query(from_value, to_value)

            if range_query:
                query |= range_query

        return query

    def make_date_overlap_query(self, from_value, to_value):
        from_value = clean_filter_value(from_value)
        to_value = clean_filter_value(to_value)

        range_query = Q()

        if from_value:
            range_query &= Q(date_to__gte=from_value)

        if to_value:
            range_query &= Q(date_from__lte=to_value)

        return range_query

    def make_range_query(self, field: str, from_value, to_value, numeric: bool = False):
        from_values = self.clean_filter_values([from_value], numeric)
        to_values = self.clean_filter_values([to_value], numeric)

        range_query = Q()

        if from_values:
            range_query &= Q(**{f"{field}__gte": from_values[0]})

        if to_values:
            range_query &= Q(**{f"{field}__lte": to_values[0]})

        return range_query

    def clean_filter_values(self, values, numeric: bool = False):
        cleaned_values = [value for value in values if value != ""]

        if not numeric:
            return cleaned_values

        return [value for value in cleaned_values if str(value).isdigit()]


class SentimentRunMixin(WorkFilterMixin):
    default_min_segment_size = DEFAULT_MIN_SEGMENT_SIZE
    default_max_segment_size = DEFAULT_MAX_SEGMENT_SIZE
    max_runs_per_user = 5
    filter_labels = {
        "search": "Поиск",
        "volume": "Том",
        "author": "Автор",
        "recipient": "Адресат",
        "genre": "Жанр",
        "language": "Язык",
        "place": "Место",
        "date": "Дата",
        "number": "Номер",
    }

    def get_selected_work_ids(self, data):
        queryset = Work.objects.exclude(plain_text="")

        if data.get("all_filtered"):
            params = QueryDict(data.get("filters_query", ""), mutable=False)
            queryset = self.apply_work_filters(queryset, params)
            return list(queryset.order_by("id").values_list("id", flat=True))

        work_ids = data.get("work_ids", [])

        return list(queryset.filter(id__in=work_ids).order_by("id").values_list("id", flat=True))

    def get_segment_size(self, raw_segment_size, default_value):
        try:
            segment_size = int(raw_segment_size or default_value)
        except (TypeError, ValueError):
            return default_value

        if segment_size < 10 or segment_size > 300:
            return default_value

        return segment_size

    def user_can_create_run(self, user):
        if not user.is_authenticated:
            return True

        if user.is_staff or user.is_superuser:
            return True

        return SentimentAnalysisRun.objects.filter(user=user).count() < self.max_runs_per_user

    def build_filters_snapshot(self, data):
        if not data.get("all_filtered"):
            return {
                "mode": "manual",
                "filters": [],
            }

        params = QueryDict(data.get("filters_query", ""), mutable=False)
        raw_filters = []
        volume_ids = set()

        for parameter, values in params.lists():
            if parameter in {"page", "ordering"}:
                continue

            if parameter == "search":
                raw_filters.extend({
                    "field": "search",
                    "label": self.filter_labels["search"],
                    "operator": "содержит",
                    "value": value,
                } for value in values if value)
                continue

            excluded = parameter.endswith("_exclude")
            normalized_parameter = parameter.removesuffix("_exclude") if excluded else parameter
            is_range = normalized_parameter.endswith("_range")
            field = normalized_parameter.removesuffix("_range") if is_range else normalized_parameter

            if field not in self.filter_labels:
                continue

            for value in values:
                if not value:
                    continue

                raw_filters.append({
                    "field": field,
                    "label": self.filter_labels[field],
                    "operator": "≠" if excluded else "=",
                    "value": self.format_snapshot_filter_value(value, is_range),
                    "raw_value": value,
                })

                if field == "volume" and str(value).isdigit():
                    volume_ids.add(int(value))

        volume_labels = {
            str(volume.id): volume.title_short or volume.title or f"Том {volume.id}"
            for volume in Volume.objects.filter(id__in=volume_ids)
        }

        for filter_item in raw_filters:
            if filter_item["field"] == "volume":
                filter_item["value"] = volume_labels.get(
                    str(filter_item["raw_value"]),
                    filter_item["value"],
                )

            filter_item.pop("raw_value", None)

        return {
            "mode": "all_filtered",
            "filters": raw_filters,
        }

    def format_snapshot_filter_value(self, value, is_range):
        if not is_range:
            return str(value)

        from_value, _, to_value = str(value).partition("..")

        if from_value and to_value:
            return f"{from_value} - {to_value}"

        if from_value:
            return f"от {from_value}"

        if to_value:
            return f"до {to_value}"

        return ""

    def create_run(
        self,
        user,
        work_ids,
        segment_size,
        max_segment_size=None,
        window_step=0,
        filters_snapshot=None,
    ):
        return SentimentAnalysisRun.objects.create(
            user=user if user.is_authenticated else None,
            model_kind="rubert",
            model_name=get_model_display_name(),
            segment_size=segment_size,
            max_segment_size=max_segment_size,
            window_step=window_step,
            works_count=len(work_ids),
            filters_snapshot=filters_snapshot or {},
            status="running",
        )

    def enqueue_run(self, run, work_ids):
        try:
            return async_task(
                "corpora.tasks.run_sentiment_analysis",
                run.id,
                work_ids,
            )
        except Exception as exc:
            run.status = "failed"
            run.error_message = str(exc) or "Не удалось поставить анализ в очередь"
            run.save(update_fields=["status", "error_message"])
            raise


class SentimentAnalysisView(SentimentRunMixin, APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            if not self.user_can_create_run(request.user):
                return Response(
                    {"detail": f"Лимит анализов на пользователя: {self.max_runs_per_user}. Удалите старый анализ, чтобы запустить новый."},
                    status=status.HTTP_403_FORBIDDEN,
                )

            min_segment_size = self.get_segment_size(
                request.data.get("min_segment_size") or request.data.get("segment_size"),
                self.default_min_segment_size,
            )
            max_segment_size = self.get_segment_size(
                request.data.get("max_segment_size"),
                self.default_max_segment_size,
            )

            if max_segment_size < min_segment_size:
                max_segment_size = max(min_segment_size, self.default_max_segment_size)

            work_ids = self.get_selected_work_ids(request.data)

            if not work_ids:
                return Response(
                    {"detail": "Выберите произведения для анализа"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            run = self.create_run(
                request.user,
                work_ids,
                segment_size=min_segment_size,
                max_segment_size=max_segment_size,
                window_step=0,
                filters_snapshot=self.build_filters_snapshot(request.data),
            )
        except Exception as exc:
            return Response(
                {"detail": str(exc) or "Не удалось запустить анализ"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        try:
            task_id = self.enqueue_run(run, work_ids)
        except Exception:
            return Response(
                {"detail": run.error_message},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return Response(
            {
                "run": SentimentAnalysisRunSerializer(run).data,
                "task_id": task_id,
                "results_count": 0,
            },
            status=status.HTTP_202_ACCEPTED,
        )


class SentimentSummaryMixin:
    def build_summary(self, results):
        result_rows = results.values(
            "original_work_id",
            "snapshot_title",
            "snapshot_author",
            "snapshot_recipient",
            "snapshot_date_from",
            "snapshot_date_to",
            "snapshot_genre",
            "snapshot_place",
        ).annotate(
            live_work_id=Max("work_id"),
            segments_count=Count("id"),
            negative_count=Count("id", filter=Q(label="-1")),
            neutral_count=Count("id", filter=Q(label="0")),
            positive_count=Count("id", filter=Q(label="1")),
            average_confidence=Avg("confidence", filter=Q(confidence__gt=0)),
        ).order_by("original_work_id")

        summaries = []

        for result in result_rows:
            segments_count = result["segments_count"] or 1
            score_sum = result["positive_count"] - result["negative_count"]
            mean_score = score_sum / segments_count

            summaries.append(
                {
                    "work_id": result["live_work_id"],
                    "original_work_id": result["original_work_id"],
                    "title": result["snapshot_title"],
                    "author": result["snapshot_author"],
                    "recipient": result["snapshot_recipient"],
                    "date": self.format_result_date(result),
                    "date_from": result["snapshot_date_from"],
                    "date_to": result["snapshot_date_to"],
                    "year": self.extract_year_from_date_to(result["snapshot_date_to"]),
                    "genre": result["snapshot_genre"],
                    "place": result["snapshot_place"],
                    "segments_count": result["segments_count"],
                    "negative_count": result["negative_count"],
                    "neutral_count": result["neutral_count"],
                    "positive_count": result["positive_count"],
                    "average_confidence": result["average_confidence"],
                    "score_sum": score_sum,
                    "mean_score": mean_score,
                    "negative_share": result["negative_count"] / segments_count,
                    "neutral_share": result["neutral_count"] / segments_count,
                    "positive_share": result["positive_count"] / segments_count,
                }
            )

        return summaries

    def format_result_date(self, result):
        date_from = result["snapshot_date_from"]
        date_to = result["snapshot_date_to"]

        if date_from and date_to and date_from != date_to:
            return f"{date_from}-{date_to}"

        return date_from or date_to

    def extract_year_from_date_to(self, date_to):
        date_text = str(date_to or "").strip()
        match = re.search(r"\d{4}", date_text)

        return match.group(0) if match else ""

    def build_totals(self, summaries):
        totals = {
            "total": 0,
            "negative": 0,
            "neutral": 0,
            "positive": 0,
        }

        for item in summaries:
            totals["total"] += item["segments_count"]
            totals["negative"] += item["negative_count"]
            totals["neutral"] += item["neutral_count"]
            totals["positive"] += item["positive_count"]

        return totals

    def build_grouped_summary(self, summaries, field):
        groups = {}

        for item in summaries:
            raw_label = item.get(field)
            label = str(raw_label) if raw_label else f"Без {'года' if field == 'year' else 'места'}"
            group = groups.setdefault(
                label,
                {
                    "label": label,
                    "works_count": 0,
                    "segments_count": 0,
                    "negative_count": 0,
                    "neutral_count": 0,
                    "positive_count": 0,
                    "score_sum": 0,
                },
            )

            group["works_count"] += 1
            group["segments_count"] += item["segments_count"]
            group["negative_count"] += item["negative_count"]
            group["neutral_count"] += item["neutral_count"]
            group["positive_count"] += item["positive_count"]
            group["score_sum"] += item["score_sum"]

        grouped_items = []

        for group in groups.values():
            segments_count = group["segments_count"] or 1

            grouped_items.append({
                **group,
                "mean_score": group["score_sum"] / segments_count,
                "negative_share": group["negative_count"] / segments_count,
                "neutral_share": group["neutral_count"] / segments_count,
                "positive_share": group["positive_count"] / segments_count,
            })

        if field == "year":
            return sorted(
                grouped_items,
                key=lambda item: (
                    not item["label"].isdigit(),
                    int(item["label"]) if item["label"].isdigit() else item["label"],
                ),
            )

        return sorted(grouped_items, key=lambda item: (-item["segments_count"], item["label"]))


class SentimentAccessMixin:
    permission_classes = [IsAuthenticated]

    def get_run_queryset(self, request):
        queryset = SentimentAnalysisRun.objects.all()

        if request.user.is_staff or request.user.is_superuser:
            return queryset

        return queryset.filter(user=request.user)


class SentimentAnalysisResultsView(SentimentAccessMixin, SentimentSummaryMixin, APIView):
    def get(self, request, run_id=None):
        try:
            run = self.get_run(request, run_id)

            if not run:
                return Response(
                    {"detail": "Результаты анализа не найдены"},
                    status=status.HTTP_404_NOT_FOUND,
                )

            results = SentimentAnalysisResult.objects.filter(run=run)

            summary = self.build_summary(results)
        except Exception as exc:
            return Response(
                {"detail": str(exc) or "Не удалось загрузить результаты анализа"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return Response({
            "run": SentimentAnalysisRunSerializer(run).data,
            "summary": summary,
            "totals": self.build_totals(summary),
            "charts": {
                "years": self.build_grouped_summary(summary, "year"),
                "places": self.build_grouped_summary(summary, "place"),
            },
        })

    def get_run(self, request, run_id):
        queryset = self.get_run_queryset(request)

        if run_id:
            return queryset.filter(id=run_id).first()

        return queryset.order_by("-created_at").first()


class SentimentAnalysisWorkFragmentsView(SentimentAccessMixin, APIView):
    def get(self, request, run_id, original_work_id):
        run = self.get_run_queryset(request).filter(id=run_id).first()

        if not run:
            return Response(
                {"detail": "Результаты анализа не найдены"},
                status=status.HTTP_404_NOT_FOUND,
            )

        fragments = list(
            SentimentAnalysisResult.objects
            .filter(run=run, original_work_id=original_work_id)
            .order_by("segment_index")
            .values(
                "segment_index",
                "word_start",
                "word_end",
                "text",
                "label",
                "confidence",
            )
        )

        return Response({
            "run": SentimentAnalysisRunSerializer(run).data,
            "original_work_id": original_work_id,
            "fragments": fragments,
        })

    def patch(self, request, run_id, original_work_id):
        run = self.get_run_queryset(request).filter(id=run_id).first()

        if not run:
            return Response(
                {"detail": "Результаты анализа не найдены"},
                status=status.HTTP_404_NOT_FOUND,
            )

        label = str(request.data.get("label") or "")
        allowed_labels = {choice[0] for choice in SentimentAnalysisResult.LABEL_CHOICES}

        if label not in allowed_labels:
            return Response(
                {"detail": "Некорректная тональность фрагмента"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            segment_index = int(request.data.get("segment_index"))
        except (TypeError, ValueError):
            return Response(
                {"detail": "Некорректный номер фрагмента"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        fragment = (
            SentimentAnalysisResult.objects
            .filter(run=run, original_work_id=original_work_id, segment_index=segment_index)
            .first()
        )

        if not fragment:
            return Response(
                {"detail": "Фрагмент не найден"},
                status=status.HTTP_404_NOT_FOUND,
            )

        fragment.label = label
        fragment.confidence = 0
        fragment.save(update_fields=["label", "confidence"])

        return Response({
            "segment_index": fragment.segment_index,
            "word_start": fragment.word_start,
            "word_end": fragment.word_end,
            "text": fragment.text,
            "label": fragment.label,
            "confidence": fragment.confidence,
        })


class SentimentAnalysisRunsView(SentimentAccessMixin, APIView):
    def get(self, request):
        runs = self.get_run_queryset(request).order_by("-created_at")

        return Response({
            "results": SentimentAnalysisRunSerializer(runs, many=True).data,
        })


class SentimentAnalysisRunDetailView(SentimentAccessMixin, APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, run_id):
        run = self.get_run_queryset(request).filter(id=run_id).first()

        if not run:
            return Response(
                {"detail": "Анализ не найден"},
                status=status.HTTP_404_NOT_FOUND,
            )

        run.delete()

        return Response(status=status.HTTP_204_NO_CONTENT)


class WorkViewSet(WorkFilterMixin, EditableModelViewSet):
    queryset = Work.objects.select_related("volume").all().order_by("id")

    filter_backends = [
        filters.OrderingFilter,
    ]

    ordering_fields = [
        "id",
        "title",
        "author",
        "genre",
        "date_from",
        "date_to",
        "number",
    ]

    def get_queryset(self):
        queryset = super().get_queryset()
        queryset = self.apply_work_filters(queryset, self.request.query_params)

        if self.action == "list":
            queryset = queryset.defer("plain_text", "raw_xml")

        return queryset

    def get_serializer_class(self):
        if self.action == "list":
            return WorkListSerializer
        return WorkDetailSerializer

    @method_decorator(xframe_options_exempt)
    @action(detail=True, methods=["get"], url_path="pdf-fragment")
    def pdf_fragment(self, request, pk=None):
        work = self.get_object()
        pdf_fragment, error_message = build_work_pdf_fragment(work)

        if not pdf_fragment:
            return Response(
                {"detail": error_message},
                status=status.HTTP_404_NOT_FOUND,
            )

        return FileResponse(
            pdf_fragment,
            as_attachment=False,
            filename=f"work-{work.id}-pages.pdf",
            content_type="application/pdf",
        )
    
    @action(detail=False, methods=["get"])
    def filters(self, request):
        return Response({
            "genres": list(
                Work.objects.exclude(genre="")
                .values_list("genre", flat=True)
                .distinct()
                .order_by("genre")
            ),
            "authors": list(
                Work.objects.exclude(author="")
                .values_list("author", flat=True)
                .distinct()
                .order_by("author")
            ),
            "recipients": list(
                Work.objects.exclude(recipient="")
                .values_list("recipient", flat=True)
                .distinct()
                .order_by("recipient")
            ),
            "languages": list(
                Work.objects.exclude(language="")
                .values_list("language", flat=True)
                .distinct()
                .order_by("language")
            ),
            "places": list(
                Work.objects.exclude(place="")
                .values_list("place", flat=True)
                .distinct()
                .order_by("place")
            ),
            "dates": list(
                sorted(
                    {
                        format_work_date_values(date_from, date_to)
                        for date_from, date_to in (
                            Work.objects.exclude(date_from="", date_to="")
                            .values_list("date_from", "date_to")
                            .distinct()
                        )
                        if format_work_date_values(date_from, date_to)
                    }
                )
            ),
            "numbers": list(
                Work.objects.exclude(number__isnull=True)
                .values_list("number", flat=True)
                .distinct()
                .order_by("number")
            ),
        })


def clean_filter_value(value):
    return str(value or "").strip()
