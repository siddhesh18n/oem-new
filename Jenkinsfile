// Put this file in the ROOT of your GitHub repo (next to manage.py).
// 1) Change 13.239.143.216 below.
pipeline {
  agent any

  options {
    timestamps()
    disableConcurrentBuilds()
    timeout(time: 30, unit: 'MINUTES')
    buildDiscarder(logRotator(numToKeepStr: '30'))
  }

  triggers { githubPush() }

  environment {
    APP_HOST = 'ubuntu@13.239.143.216'
  }

  stages {
    stage('Test') {
      environment {
        // Dummy values so the payment tests (which mock Cashfree) can run. Never used against the real API.
        CASHFREE_APP_ID = 'ci-test-app-id'
        CASHFREE_SECRET_KEY = 'ci-test-secret-key'
      }
      steps {
        sh '''
          set -e
          python3 -m venv .venv
          . .venv/bin/activate
          pip install --quiet --upgrade pip
          pip install --quiet -r requirements.txt
          python manage.py check
          python manage.py test --noinput
        '''
      }
    }

    stage('Deploy') {
      // only the main branch is deployed
      when { expression { env.GIT_BRANCH == 'origin/main' || env.GIT_BRANCH == 'main' } }
      steps {
        // The key can only run the deploy script on the app server, with this commit id.
        sshagent(credentials: ['app-server-deploy']) {
          sh 'ssh -o BatchMode=yes -o StrictHostKeyChecking=yes "$APP_HOST" "$GIT_COMMIT"'
        }
      }
    }
  }

  post {
    always { deleteDir() }
  }
}
