"""Check USB camera capture without starting pose inference."""
import argparse
import time

from app.services.camera_service import CameraService


def main():
    parser = argparse.ArgumentParser(description="Check camera capture")
    parser.add_argument("--camera", type=int, default=0)
    parser.add_argument("--seconds", type=float, default=3)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    if args.camera < 0 or args.seconds <= 0:
        parser.error("Camera index must be nonnegative and duration must be positive")
    camera = CameraService(args.camera)
    frames = 0
    try:
        camera.open()
        print(camera.mode)
        started = time.monotonic()
        while time.monotonic() - started < args.seconds:
            frame = camera.read()
            if frame is None:
                raise RuntimeError("Camera returned no frame")
            frames += 1
            if args.preview:
                import cv2
                cv2.imshow("Camera check", frame)
                if cv2.waitKey(1) & 0xFF in (ord("q"), 27):
                    break
        elapsed = time.monotonic() - started
        print(f"Received {frames} frames in {elapsed:.2f}s ({frames / elapsed:.1f} FPS)")
        if not frames:
            raise RuntimeError("No frames received")
    finally:
        camera.close()
        if args.preview:
            import cv2
            cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
