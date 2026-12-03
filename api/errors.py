class ApiError(Exception):
    def __init__(self, message, status=400, **details):
        super().__init__(message)
        self.status = status
        self.payload = {'ok': False, 'error': message, **details}
