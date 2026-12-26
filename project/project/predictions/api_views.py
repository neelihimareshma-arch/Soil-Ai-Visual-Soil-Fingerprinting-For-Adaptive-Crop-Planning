from django.core.exceptions import ValidationError
from rest_framework import permissions, status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from .ml_service import model_registry, validate_uploaded_image
from .models import SoilPrediction


def _serialize_prediction(pred: SoilPrediction, request=None) -> dict:
    image_url = None
    if pred.image:
        image_url = request.build_absolute_uri(pred.image.url) if request else pred.image.url
    return {
        "id": pred.id,
        "mode": pred.mode,
        "image_url": image_url,
        "soil_type": pred.soil_type,
        "crop_soil_type": pred.crop_soil_type,
        "confidence": pred.confidence,
        "parameters": {
            "nitrogen": pred.nitrogen,
            "phosphorus": pred.phosphorus,
            "potassium": pred.potassium,
            "ph": pred.ph,
            "rainfall": pred.rainfall,
            "temperature": pred.temperature,
        },
        "recommended_crop": pred.recommended_crop,
        "top_crops": pred.top_crops,
        "fingerprint": pred.fingerprint,
        "advisory": pred.advisory,
        "created_at": pred.created_at.isoformat(),
    }


class PredictAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [JSONParser, FormParser]

    def post(self, request):
        try:
            soil_type = str(request.data.get("soil_type", "Loamy"))
            nitrogen = float(request.data.get("nitrogen", 80))
            phosphorus = float(request.data.get("phosphorus", 45))
            potassium = float(request.data.get("potassium", 45))
            ph = float(request.data.get("ph", 6.5))
            rainfall = float(request.data.get("rainfall", 100))
            temperature = float(request.data.get("temperature", 25))
        except (TypeError, ValueError):
            return Response({"error": "Invalid numeric parameter."}, status=status.HTTP_400_BAD_REQUEST)

        res = model_registry.predict_crops_from_params(
            soil_type=soil_type,
            nitrogen=nitrogen,
            phosphorus=phosphorus,
            potassium=potassium,
            ph=ph,
            rainfall=rainfall,
            temperature=temperature,
        )
        pred = SoilPrediction.objects.create(
            user=request.user,
            mode=SoilPrediction.Mode.MANUAL,
            soil_type=res["soil_type"],
            crop_soil_type=res["crop_soil_type"],
            confidence=res["top_3_crops"][0]["score"] if res["top_3_crops"] else 100.0,
            nitrogen=nitrogen,
            phosphorus=phosphorus,
            potassium=potassium,
            ph=ph,
            rainfall=rainfall,
            temperature=temperature,
            recommended_crop=res["recommended_crop"],
            top_crops=res["top_3_crops"],
            advisory=res["advisory"],
        )
        return Response(_serialize_prediction(pred, request), status=status.HTTP_201_CREATED)


class DetectAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        image_file = request.FILES.get("image")
        try:
            validate_uploaded_image(image_file)
        except ValidationError as exc:
            return Response({"error": exc.message}, status=status.HTTP_400_BAD_REQUEST)

        pred = SoilPrediction.objects.create(
            user=request.user,
            mode=SoilPrediction.Mode.IMAGE,
            image=image_file,
            soil_type="Pending",
            recommended_crop="Pending",
        )
        try:
            res = model_registry.predict_soil_image(pred.image.path)
            pred.soil_type = res["soil_type"]
            pred.crop_soil_type = res["crop_soil_type"]
            pred.confidence = res["confidence"]
            pred.nitrogen = res["params"]["nitrogen"]
            pred.phosphorus = res["params"]["phosphorus"]
            pred.potassium = res["params"]["potassium"]
            pred.ph = res["params"]["ph"]
            pred.rainfall = res["params"]["rainfall"]
            pred.temperature = res["params"]["temperature"]
            pred.recommended_crop = res["recommended_crop"]
            pred.top_crops = res["top_3_crops"]
            pred.fingerprint = res["fingerprint"]
            pred.advisory = res["advisory"]
            pred.save()
        except Exception as exc:
            pred.delete()
            return Response({"error": str(exc)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        return Response(_serialize_prediction(pred, request), status=status.HTTP_201_CREATED)


class HistoryAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        preds = SoilPrediction.objects.filter(user=request.user)[:50]
        return Response([_serialize_prediction(p, request) for p in preds])
