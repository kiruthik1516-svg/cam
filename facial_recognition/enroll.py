import os
import sys
from pathlib import Path
from typing import Any, Dict, Iterable

import cv2
import numpy as np

_workspace_root = str(Path(__file__).resolve().parent.parent)
if _workspace_root not in sys.path:
    sys.path.insert(0, _workspace_root)

from facial_recognition.detector import CommercialFaceDetector


def find_image_files(folder_path: Path) -> Iterable[Path]:
    for root, _, files in os.walk(folder_path):
        for filename in files:
            if filename.lower().endswith(('.jpg', '.jpeg', '.png', '.bmp')):
                yield Path(root) / filename


def build_gallery(known_faces_dir: Path, gallery_path: Path, use_gpu: bool, det_size: tuple[int, int], model_name: str = "auto") -> None:
    if not known_faces_dir.exists() or not known_faces_dir.is_dir():
        raise FileNotFoundError(f'Known faces directory not found: {known_faces_dir}')

    detector = CommercialFaceDetector(use_gpu=use_gpu, det_size=det_size, model_name=model_name)

    labels: list[str] = []
    embeddings: list[np.ndarray] = []

    for person_dir in sorted(known_faces_dir.iterdir()):
        if not person_dir.is_dir():
            continue
        person_name = person_dir.name
        for image_path in sorted(find_image_files(person_dir)):
            image = cv2.imread(str(image_path))
            if image is None:
                print(f'Warning: unable to read {image_path}, skipping')
                continue
            faces = detector.detect(image)
            if not faces:
                print(f'Warning: no face detected in {image_path}, skipping')
                continue
            best = max(faces, key=lambda f: (f['bbox'][2] - f['bbox'][0]) * (f['bbox'][3] - f['bbox'][1]))
            embedding = detector.extract_embedding(image, best)
            if embedding is None or embedding.size == 0:
                print(f'Warning: no embedding for {image_path}, skipping')
                continue
            labels.append(person_name)
            embeddings.append(np.asarray(embedding, dtype=np.float32))
            print(f'Enrolled {person_name} from {image_path.name} ({detector.embedding_model_version})')

    if len(labels) == 0:
        print('No faces enrolled. The gallery will be empty.')
        np.savez_compressed(gallery_path, labels=np.array([], dtype=str), embeddings=np.zeros((0, 512), dtype=np.float32))
    else:
        np.savez_compressed(gallery_path, labels=np.array(labels, dtype=str), embeddings=np.stack(embeddings))
        print(f'Saved gallery with {len(labels)} enrolled faces to {gallery_path} ({detector.embedding_model_version})')


def load_yaml_config(path: Path) -> Dict[str, Any]:
    import yaml

    with path.open('r', encoding='utf-8') as stream:
        return yaml.safe_load(stream)


if __name__ == '__main__':
    base_dir = Path(__file__).resolve().parent
    config_path = base_dir / 'config.yaml'
    config: Dict[str, Any] = load_yaml_config(config_path)
    
    known_faces_dir = Path(config.get('known_faces_dir', 'known_faces'))
    if not known_faces_dir.is_absolute():
        known_faces_dir = base_dir / known_faces_dir
        
    gallery_path = Path(config.get('gallery_path', 'known_faces/gallery.npz'))
    if not gallery_path.is_absolute():
        gallery_path = base_dir / gallery_path
        
    use_gpu = bool(config.get('use_gpu', False))
    inference_width = int(config.get('inference_frame_width', 640))
    inference_height = int(config.get('inference_frame_height', 640))

    model_name = str(config.get('cpu_detector_model', os.environ.get('FACE_MODEL_PACK', 'auto')))

    try:
        build_gallery(known_faces_dir, gallery_path, use_gpu, (inference_width, inference_height), model_name=model_name)
    except Exception as exc:
        print(f'Enrollment failed: {exc}')
        sys.exit(1)
