"""Start the Yiqiao app."""
from backend.server import main
from backend.speech_launcher import managed_speech
if __name__ == '__main__':
    with managed_speech():
        main()
