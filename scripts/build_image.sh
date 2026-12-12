#!/bin/sh
# Build the demo image from what is COMMITTED in git (so local clutter such as old demo databases never ends up in it).
#   sh scripts/build_image.sh [tag=hackstage:demo]
# Commit your changes first. Needs Git and Docker. Works in Git Bash on Windows.
set -e
TAG="${1:-hackstage:demo}"
git archive --format=tar HEAD | docker build -t "$TAG" -
echo "built $TAG  (minikube: minikube image load $TAG | kind: kind load docker-image $TAG)"
