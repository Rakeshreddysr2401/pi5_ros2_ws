#!/bin/bash
# v9 data: owner replays + synthetic/general audio through the measured speaker->room->mic channel.
set -e
cd ~/kino_wake
P="conda run -n wake --no-capture-output python featurize_stream.py"
ALIGN_MODEL=models/v8.onnx $P owner real/replay_train_pos real/replay_train_neg owner_replay
$P files data/sfeat/general_train_ch.npy $(ls data/split/gtrain/*.wav | awk 'NR%2==0') --ir data/channel_ir.npy
$P synth data/sfeat/positive_features_train_ch.npy models/hey_kino/positive_train --ir data/channel_ir.npy
$P synth data/sfeat/negative_features_train_ch.npy models/hey_kino/negative_train --ir data/channel_ir.npy
echo ALL DONE
