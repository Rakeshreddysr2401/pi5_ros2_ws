#!/bin/bash
# Rebuild every training/validation feature set with the robot's streaming pipeline -> data/sfeat/
set -e
cd ~/kino_wake
P="conda run -n wake --no-capture-output python featurize_stream.py"
$P owner
$P files data/sfeat/general_val.npy data/split/gval
$P files data/sfeat/general_train.npy data/split/gtrain
$P files data/sfeat/gated_train.npy data/split/gtrain_gated
$P files data/sfeat/room_train.npy data/split/room_train
$P files data/sfeat/owner_old.npy data/split/owner_old/neg data/split/owner_old/neg_gated
$P synth data/sfeat/positive_features_test.npy models/hey_kino/positive_test
$P synth data/sfeat/negative_features_test.npy models/hey_kino/negative_test
$P synth data/sfeat/positive_features_train.npy models/hey_kino/positive_train
$P synth data/sfeat/negative_features_train.npy models/hey_kino/negative_train
echo ALL DONE
