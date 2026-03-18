"""
Database module for Study Plan Expert System
Provides in-memory storage for user data and study plans
"""

class Database:
    def __init__(self):
        self.users = {}
        self.plans = {}
        self.user_counter = 0
        self.plan_counter = 0
    
    def login_user(self, email, password):
        """Authenticate user login"""
        for user_id, user in self.users.items():
            if user['email'] == email and user['password'] == password:
                return {
                    'id': user_id,
                    'username': user['username'],
                    'email': user['email']
                }
        return None
    
    def get_user_by_id(self, user_id):
        """Get user by ID for auto-login"""
        if user_id in self.users:
            user = self.users[user_id]
            return {
                'id': user_id,
                'username': user['username'],
                'email': user['email']
            }
        return None
    
    def create_user(self, username, email, password):
        """Create a new user account"""
        for user in self.users.values():
            if user['email'] == email:
                return None
        
        self.user_counter += 1
        user_id = self.user_counter
        
        self.users[user_id] = {
            'id': user_id,
            'username': username,
            'email': email,
            'password': password
        }
        
        return {
            'id': user_id,
            'username': username,
            'email': email
        }
    
    def save_study_plan(self, user_id, plan_data):
        """Save a study plan for a user with expert system data"""
        self.plan_counter += 1
        plan_id = self.plan_counter
        
        self.plans[plan_id] = {
            'id': plan_id,
            'user_id': user_id,
            'plan_data': plan_data,
            'rules_applied': plan_data.get('rules_applied', []),
            'explanation_text': plan_data.get('explanation_text', ''),
            'conclusions': plan_data.get('conclusions', {}),
            'facts': plan_data.get('facts', {}),
            'timestamp': plan_data.get('timestamp', '')
        }
        
        return plan_id
    
    def get_user_plans(self, user_id):
        """Get all study plans for a user"""
        user_plans = []
        for plan_id, plan in self.plans.items():
            if plan['user_id'] == user_id:
                user_plans.append({
                    'id': plan_id,
                    'plan_date': plan['plan_data'].get('plan_date', ''),
                    'total_hours': plan['plan_data'].get('total_hours', 0),
                    'subjects_count': plan['plan_data'].get('subjects_count', 0),
                    'urgency': plan['conclusions'].get('urgency', 0),
                    'plan_type': plan['conclusions'].get('plan_type', 'Unknown'),
                    'rules_fired': len(plan['rules_applied'])
                })
        
        return user_plans
    
    def get_plan_details(self, plan_id):
        """Get detailed information about a specific plan"""
        if plan_id in self.plans:
            return self.plans[plan_id]['plan_data']
        
        return None
    
    def get_latest_plan(self, user_id):
        """Get the most recent study plan for a user"""
        user_plans = self.get_user_plans(user_id)
        
        if not user_plans:
            return None
        
        latest_plan_id = None
        latest_timestamp = None
        
        for plan_id, plan in self.plans.items():
            if plan['user_id'] == user_id:
                plan_timestamp = plan.get('timestamp', '')
                if latest_timestamp is None or plan_timestamp > latest_timestamp:
                    latest_timestamp = plan_timestamp
                    latest_plan_id = plan_id
        
        if latest_plan_id:
            return self.get_plan_details(latest_plan_id)
        
        return None
